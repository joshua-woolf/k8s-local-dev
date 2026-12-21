"""Lifecycle for local application dependencies. Only Secret references go through Helm."""

import base64
import json
import secrets
import subprocess
from contextlib import contextmanager
from pathlib import Path

import yaml
from ops import context, diff, get, kube, run, secret

directory = Path("values/addons")
modules = {path.stem for path in directory.glob("*.yaml")} | {"argocd"}
tcp = {"mailpit": 1025, "nats": 4222, "temporal": 7233}
web_apps = json.loads(Path("src/dashboard/client/apps.json").read_text())


def save(name, values, namespace="data", update=False):
    flags = ["apply", "--server-side", "--field-manager=localdev"] if update else ["create"]
    kube(
        *flags,
        "-f",
        "-",
        text=json.dumps(
            {
                "apiVersion": "v1",
                "kind": "Secret",
                "metadata": {"name": name, "namespace": namespace},
                "data": {key: base64.b64encode(value.encode()).decode() for key, value in values.items()},
            }
        ),
    )


def ensure(name, values, namespace="data"):
    if not get("secret/" + name, namespace, optional=True):
        save(name, values, namespace)
    return secret(name, namespace)


def prepare(name):
    password = secrets.token_hex(24)
    if name == "mailpit":
        ensure(
            "mailpit-credentials",
            {"username": "mailpit", "password": password, "auth": "mailpit:" + password},
        )
    elif name == "garage":
        ensure("garage-private", {"rpc": secrets.token_hex(32)})
        ensure(
            "garage-credentials", {"access": "GK" + secrets.token_hex(12), "secret": secrets.token_hex(32)}
        )
    elif name == "nats":
        ensure("nats-credentials", {"username": "development", "password": password})
    else:
        from platform_services import configure

        configure(name)


def render(name):
    return run(
        "helm", "template", name, "charts/addon", "-f", str(directory / (name + ".yaml")), capture=True
    )


def deploy(name, preview=False):
    if name == "argocd":
        from platform_services import argo

        return argo(preview)
    text = render(name)
    if preview:
        return diff("-f", "-", text=text)
    prepare(name)
    kube("apply", "-f", "-", text=text)
    for doc in yaml.safe_load_all(text):
        if not doc:
            continue
        target = doc["metadata"]["name"]
        if doc["kind"] == "Deployment":
            kube("-n", "data", "rollout", "status", "deployment/" + target, "--timeout=540s")
        if doc["kind"] == "Ingress":
            kube(
                "-n",
                "data",
                "wait",
                "--for=condition=Ready",
                "certificate/" + target + "-tls",
                "--timeout=180s",
            )
    if name == "litellm":
        from platform_services import ai_key, wait_for

        wait_for(lambda: ai_key("workstation"), "LiteLLM key service")
    if name == "hoppscotch":
        from engineering import collection

        collection()
    if name in {"temporal", "authentik", "openbao"}:
        from platform_services import bootstrap

        bootstrap(name)


def suspend(name):
    if name == "argocd":
        kube(
            "-n",
            "argocd",
            "scale",
            "deployments,statefulsets",
            "-l",
            "app.kubernetes.io/instance=argocd",
            "--replicas=0",
        )
    else:
        kube("-n", "data", "scale", "deployments", "-l", "localdev.module=" + name, "--replicas=0")


@contextmanager
def forward(name):
    """Use an ephemeral loopback port. No change to existing Kind node mappings."""
    proc = subprocess.Popen(
        [
            "kubectl",
            "--context",
            context,
            "-n",
            "data",
            "port-forward",
            "--address",
            "127.0.0.1",
            "svc/" + name,
            ":" + str(tcp[name]),
        ],
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        line = proc.stdout.readline()
        if not line.startswith("Forwarding from 127.0.0.1:"):
            raise SystemExit("Cannot forward " + name)
        yield int(line.split(" ->")[0].split(":")[-1])
    finally:
        proc.terminate()
        proc.communicate(timeout=10)


def display(enabled, command):
    if command == "ports":
        for app in web_apps:
            if app["feature"] in enabled:
                print(f"https://{app['host']}.k8s.localhost{app.get('path', '')}  # {app['name']}")
    for name in sorted(enabled & modules):
        if command == "ports":
            if name == "garage":
                print("https://s3.k8s.localhost")
            if name == "nats":
                print("make forward SERVICE=nats-monitor  # http://127.0.0.1:8222/")
            if name in tcp:
                print(f"make forward SERVICE={name}  # 127.0.0.1:{tcp[name]}")
        elif name in {"mailpit", "garage", "nats", "authentik", "openbao"}:
            values = secret(name + "-credentials")
            print(name, *(f"{k}={v}" for k, v in values.items() if k not in {"auth", "unseal"}))
            if name == "authentik":
                for role in ("developer", "operator"):
                    print("authentik", role, secret("authentik-" + role)["password"])
        elif name == "litellm":
            settings = secret("litellm-private")
            if "UI_PASSWORD" in settings:
                print("litellm UI", settings["UI_USERNAME"], settings["UI_PASSWORD"])
            print("litellm local", secret("workstation-ai", "applications")["key"])
        elif name == "argocd" and get("secret/argocd-initial-admin-secret", "argocd", optional=True):
            print("argocd admin", secret("argocd-initial-admin-secret", "argocd")["password"])
