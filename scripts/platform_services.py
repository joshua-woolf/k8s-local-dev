"""Bootstrap optional platform services without rendering database or admin keys."""

import base64
import hashlib
import json
import os
import re
import secrets
import ssl
import time
from pathlib import Path
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from addons import ensure, save
from apps import sql
from ops import context, get, kube, run, secret

argo_repo = "https://argoproj.github.io/argo-helm"
argo_version = "10.20.12"
argo_args = [
    "argo-cd",
    "--repo",
    argo_repo,
    "--version",
    argo_version,
    "--namespace",
    "argocd",
    "-f",
    "values/argocd.yaml",
]


def argo(preview):
    helm = ["helm", "--kube-context", context]
    if preview:
        # Never emit a rendered Secret or a diff of a live admin key.
        run(*helm, "upgrade", "argocd", *argo_args, "--dry-run=server", "--hide-secret", capture=True)
        return
    run(
        *helm,
        "upgrade",
        "--install",
        "argocd",
        *argo_args,
        "--create-namespace",
        "--wait",
        "--timeout",
        "10m",
        capture=True,
    )
    kube("-n", "argocd", "wait", "--for=condition=Ready", "certificate/argocd-server-tls", "--timeout=180s")


def api(host, path, data=None, token=None, method=None, headers=None):
    headers = {"Content-Type": "application/json", **(headers or {})}
    if token:
        headers["Authorization"] = "Bearer " + token
    req = Request(
        f"https://{host}.k8s.localhost" + path,
        headers=headers,
        method=method,
        data=json.dumps(data).encode() if data is not None else None,
    )
    tls = ssl.create_default_context(cafile=os.environ["CA_ROOT"] + "/rootCA.pem")
    with urlopen(req, context=tls, timeout=60) as response:
        body = response.read()
        return json.loads(body) if body else None


def wait_for(check, label, attempts=80):
    for _ in range(attempts):
        try:
            if check():
                return
        except (URLError, TimeoutError):
            pass
        time.sleep(3)
    raise SystemExit("Timed out waiting for " + label)


def model_settings(settings):
    """Only switch providers when the entire remote configuration is supplied."""
    remote = [os.getenv(k) for k in ("AI_BASE_URL", "AI_MODEL", "AI_KEY_FILE")]
    local = os.getenv("OLLAMA_MODEL") or os.getenv("OLLAMA_BASE_URL")
    if any(remote):
        base, model, key_file = remote
        if local or not all(remote):
            raise SystemExit("Supply AI_BASE_URL, AI_MODEL and AI_KEY_FILE together without Ollama overrides")
        url = urlsplit(base)
        if url.scheme != "https" or not url.hostname or url.username or url.query or url.fragment:
            raise SystemExit("Use a trusted HTTPS provider endpoint without credentials or query parameters")
        key = Path(key_file).read_text().strip()
        if not key:
            raise SystemExit("Provider key file is empty")
        return {"UPSTREAM_MODEL": "openai/" + model, "UPSTREAM_URL": base, "UPSTREAM_KEY": key}
    if not local and settings.get("UPSTREAM_MODEL", "").startswith("openai/"):
        return {key: settings[key] for key in ("UPSTREAM_MODEL", "UPSTREAM_URL", "UPSTREAM_KEY")}
    previous = settings.get("UPSTREAM_MODEL", "")
    reuse = previous.startswith("ollama_chat/")
    model = os.getenv("OLLAMA_MODEL") or (previous.split("/", 1)[1] if reuse else "smollm2:135m")
    base = os.getenv("OLLAMA_BASE_URL") or (
        settings["UPSTREAM_URL"] if reuse else "http://host.rancher-desktop.internal:11434"
    )
    return {"UPSTREAM_MODEL": "ollama_chat/" + model, "UPSTREAM_URL": base, "UPSTREAM_KEY": "ollama"}


def configure(name):
    if name == "openbao":
        return
    if name not in ("temporal", "litellm", "hoppscotch", "authentik"):
        raise SystemExit("Unsupported platform database")
    databases = [name] + (["temporal_visibility"] if name == "temporal" else [])
    if not get("secret/" + name + "-private", optional=True):
        if sql(f"SELECT 1 FROM pg_roles WHERE rolname='{name}'"):
            raise SystemExit("Platform database role exists without credentials")
        password = secrets.token_hex(24)
        settings = {"POSTGRES_PWD": password}
        if name == "authentik":
            login = ensure(
                "authentik-credentials", {"username": "akadmin", "password": secrets.token_hex(20)}
            )
            salt = secrets.token_hex(12)
            digest = hashlib.pbkdf2_hmac("sha256", login["password"].encode(), salt.encode(), 1000000)
            settings.update(
                AUTHENTIK_SECRET_KEY=secrets.token_hex(48),
                AUTHENTIK_BOOTSTRAP_TOKEN=secrets.token_hex(32),
                AUTHENTIK_BOOTSTRAP_EMAIL="admin@example.test",
                AUTHENTIK_POSTGRESQL__PASSWORD=password,
                AUTHENTIK_BOOTSTRAP_PASSWORD_HASH=f"pbkdf2_sha256$1000000${salt}${base64.b64encode(digest).decode()}",
            )
        elif name in {"litellm", "hoppscotch"}:
            settings["DATABASE_URL"] = f"postgresql://{name}:{password}@postgres-rw.data:5432/{name}"
            if name == "litellm":
                settings["LITELLM_MASTER_KEY"] = "sk-" + secrets.token_hex(32)
            else:
                settings["DATA_ENCRYPTION_KEY"] = secrets.token_hex(16)
        save(name + "-private", settings)
    settings = secret(name + "-private")
    if name == "litellm":
        updated = {**settings, **model_settings(settings)}
        updated.setdefault("UI_USERNAME", "admin")
        updated.setdefault("UI_PASSWORD", secrets.token_hex(24))
        if updated != settings:
            save("litellm-private", updated, update=True)
            if get("deployment/litellm", optional=True):
                kube("-n", "data", "rollout", "restart", "deployment/litellm")
    if not re.fullmatch("[0-9a-f]{48}", settings["POSTGRES_PWD"]):
        raise SystemExit("Unexpected database credential format")
    if not sql(f"SELECT 1 FROM pg_roles WHERE rolname='{name}'"):
        sql(f"CREATE ROLE {name} LOGIN PASSWORD '{settings['POSTGRES_PWD']}'")
    for db in databases:
        owner = sql(f"SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname='{db}'")
        if owner and owner != name:
            raise SystemExit("Refusing to take ownership of " + db)
        if not owner:
            sql(f"CREATE DATABASE {db} OWNER {name}")


def namespace(name):
    def ready():
        return (
            kube(
                "-n",
                "data",
                "exec",
                "deploy/temporal",
                "-c",
                "admin",
                "--",
                "temporal",
                "operator",
                "cluster",
                "health",
                check=False,
            )
            == 0
        )

    wait_for(ready, "Temporal frontend")
    args = ["-n", "data", "exec", "deploy/temporal", "-c", "admin", "--", "temporal", "operator", "namespace"]
    if kube(*args, "describe", "--namespace", name, check=False):
        kube(*args, "create", "--namespace", name, "--retention", "7d")


def bao(path, data=None, token=None, method=None):
    return api(
        "secrets", "/v1/" + path, data, headers={"X-Vault-Token": token} if token else {}, method=method
    )


def bootstrap(name):
    if name == "temporal":
        namespace("default")
    if name == "authentik":
        from identity import setup

        setup()
    if name == "openbao":
        wait_for(lambda: bao("sys/seal-status"), "OpenBao")
        status = bao("sys/seal-status")
        if not status["initialized"]:
            if get("secret/openbao-credentials", optional=True):
                raise SystemExit("Refusing to initialize an empty OpenBao over existing credentials")
            result = bao("sys/init", {"secret_shares": 1, "secret_threshold": 1})
            save("openbao-credentials", {"token": result["root_token"], "unseal": result["keys_base64"][0]})
        admin = secret("openbao-credentials")
        if status["sealed"] and bao("sys/unseal", {"key": admin["unseal"]})["sealed"]:
            raise SystemExit("OpenBao still sealed")
        if "local/" not in bao("sys/mounts", token=admin["token"]):
            bao("sys/mounts/local", {"type": "kv", "options": {"version": "2"}}, admin["token"])


def app_token(name):
    admin = secret("openbao-credentials")["token"]
    policy = "local-" + name
    bao(
        "sys/policies/acl/" + policy,
        {"policy": f'path "local/data/{name}/*" {{ capabilities = ["read"] }}'},
        admin,
    )
    value = bao("auth/token/create", {"policies": [policy], "ttl": "24h", "display_name": policy}, admin)
    return value["auth"]["client_token"]


def ai_key(name):
    store = name + "-ai"
    if not get("secret/" + store, "applications", optional=True):
        key = secret("litellm-private")["LITELLM_MASTER_KEY"]
        value = api("ai", "/key/generate", {"models": ["local"], "key_alias": "local-" + name}, key)
        save(store, {"key": value["key"]}, "applications")
    return secret(store, "applications")["key"]
