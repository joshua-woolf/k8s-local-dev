"""Host-side recovery and API client tooling, kept out of cluster credentials."""

import json
import os
import re
import sys
import tempfile
from pathlib import Path

from data import digest, require, root
from ops import features, get, run


def archive(command):
    name = os.getenv("BACKUP", "")
    require(re.fullmatch(r"\d{8}-\d{6}", name), "BACKUP=<timestamp>")
    folder = root / name
    require(
        os.getenv("RESTIC_REPOSITORY") and os.getenv("RESTIC_PASSWORD_FILE"),
        "RESTIC_REPOSITORY and RESTIC_PASSWORD_FILE",
    )
    if command == "archive":
        verify(folder)
        run("restic", "backup", "--tag", "k8s-local-dev", str(folder))
    else:
        snapshot = os.getenv("SNAPSHOT", "")
        require(re.fullmatch("[a-f0-9]{8,64}", snapshot), "SNAPSHOT=<id>")
        require(not folder.exists(), "backup destination already exists")
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=root) as temp:
            run("restic", "restore", snapshot, "--target", temp, "--verify", "--include", f"**/{name}/**")
            matches = list(Path(temp).rglob(name + "/manifest.json"))
            require(len(matches) == 1, "matching export in snapshot")
            verify(matches[0].parent)
            matches[0].parent.rename(folder)
        print("Recovered export. Use make restore CONFIRM=1 BACKUP=" + name + " on an empty target.")


def verify(folder):
    manifest = json.loads((folder / "manifest.json").read_text())
    require(
        {f.name: digest(f) for f in folder.iterdir() if f.name != "manifest.json"} == manifest["files"],
        "backup checksums",
    )


def collection():
    items = get("ingress", "applications")["items"]
    folders = []
    for item in items:
        rules = item["spec"].get("rules") or []
        host = rules[0].get("host", "") if rules else ""
        if not host.endswith(".k8s.localhost"):
            continue
        name = item["metadata"]["name"]
        paths = [("GET", "/"), ("GET", "/healthz")]
        if name == "orders-api":
            paths.append(("POST", "/orders"))
        folders.append(
            {
                "v": 10,
                "name": name,
                "folders": [],
                "headers": [],
                "variables": [],
                "auth": {"authType": "inherit", "authActive": True},
                "requests": [
                    {
                        "v": "17",
                        "name": method + " " + path,
                        "method": method,
                        "endpoint": "https://" + host + path,
                        "params": [],
                        "headers": [],
                        "auth": {"authType": "none", "authActive": True},
                        "body": {"contentType": None, "body": None},
                        "preRequestScript": "",
                        "testScript": "",
                        "requestVariables": [],
                        "responses": {},
                        "description": None,
                    }
                    for method, path in paths
                ],
            }
        )
    path = Path(".state/hoppscotch.json")
    path.write_text(json.dumps(folders, indent=2))
    print(f"{len(folders)} app collections in {path}")


if __name__ == "__main__":
    os.umask(0o077)
    command = sys.argv[1]
    if command in ("archive", "recover"):
        archive(command)
    elif command == "collection":
        collection()
    elif command == "sso":
        from identity import grafana

        enabled = os.getenv("SSO") == "on"
        require(os.getenv("SSO") in ("on", "off"), "SSO=on or off")
        require(
            "core" in features() and (not enabled or "authentik" in features()), "enable core and authentik"
        )
        grafana(enabled)
