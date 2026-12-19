"""Report newer stable chart versions and comparable registry tags, without changing pins."""

import json
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from ops import platform, run


def latest(image):
    image = image.split("@")[0]
    repo, _, tag = image.rpartition(":")
    parts = re.fullmatch(r"(v?)(\d+(?:\.\d+)+)([-\w.]*)", tag)
    if not parts:
        return f"{image} (manual review)"
    prefix, numbers, suffix = parts.groups()
    try:
        tags = subprocess.check_output(["crane", "ls", repo], text=True, timeout=90).splitlines()
    except (subprocess.SubprocessError, OSError):
        return image + " (registry unavailable)"
    pattern = re.compile(prefix + r"(\d+(?:\.\d+){" + str(numbers.count(".")) + "})" + re.escape(suffix))
    versions = [m[1] for t in tags if (m := pattern.fullmatch(t))]
    newest = max([numbers, *versions], key=lambda v: tuple(map(int, v.split("."))))
    return f"{image} -> {prefix}{newest}{suffix}" if newest != numbers else image


def main():
    run("helmfile", "repos")
    for chart in platform["releases"]:
        name = chart["chart"]
        versions = json.loads(run("helm", "search", "repo", name, "-o", "json", capture=True))
        newest = next(v["version"] for v in versions if v["name"] == name)
        print(name, chart["version"], "->", newest, flush=True)
    images = set()
    for path in [
        *Path("manifests").rglob("*.yaml"),
        *Path("src").glob("*/*Dockerfile"),
        *Path("charts").rglob("*.yaml"),
        Path("examples/orders-api/Dockerfile"),
    ]:
        images.update(
            re.findall(r"^\s*(?:image:|imageName:|FROM) +([\w./-]+:[^\s]+)", path.read_text(), re.MULTILINE)
        )
    with ThreadPoolExecutor(4) as pool:
        for result in pool.map(latest, sorted(i for i in images if not i.startswith("local/"))):
            print(result, flush=True)
    for lock in ("scripts/requirements.txt", "examples/orders-api/requirements.txt"):
        current = {v.strip() for v in Path(lock).read_text().splitlines() if "==" in v}
        available = run(
            "uv",
            "pip",
            "compile",
            "--upgrade",
            "--python",
            "3.14",
            "--universal",
            "--no-header",
            "--no-annotate",
            lock.replace(".txt", ".in"),
            capture=True,
        )
        print(lock, sorted(set(available.splitlines()) - current))
    status = run("npm", "--prefix", "src/dashboard", "outdated", "--package-lock-only", check=False)
    if status > 1:
        raise SystemExit(status)


if __name__ == "__main__":
    main()
