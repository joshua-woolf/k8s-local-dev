"""Provision app dependencies outside Helm so release history never stores passwords."""

import os
import re
import secrets
import shutil
import sys
from pathlib import Path
from urllib.parse import quote

import yaml
from ops import cluster, context, features, get, kube, run, secret

namespace = "applications"
reserved = {
    "postgres",
    "dashboard",
    "grafana",
    "pgadmin",
    "valkey-ui",
    "valkey",
    "kafka",
    "clickhouse",
    "kafbat",
}


def check_name(name):
    if not re.fullmatch(r"[a-z][a-z0-9-]{0,38}[a-z0-9]|[a-z]", name) or name in reserved:
        raise SystemExit("Use a unique lowercase DNS label, starting with a letter, up to 40 characters")
    return name


def sql(statement):
    return kube(
        "-n",
        "data",
        "exec",
        "-i",
        "postgres-1",
        "--",
        "psql",
        "-XqAt",
        "-v",
        "ON_ERROR_STOP=1",
        "-U",
        "postgres",
        "-d",
        "postgres",
        text=statement,
        capture=True,
    )


def database(name):
    check_name(name)
    db = "local_" + name.replace("-", "_")
    credential = name + "-db"
    existing = get("secret/" + credential, namespace, optional=True)
    if not existing:
        if sql(
            f"SELECT 1 FROM pg_roles WHERE rolname='{db}' UNION SELECT 1 FROM pg_database WHERE datname='{db}'"
        ):
            raise SystemExit("Existing database or role lacks its app secret. Refusing to take ownership.")
        create_secret(credential, {"password": secrets.token_hex(24)})
    password = secret(credential, namespace)["password"]
    if not re.fullmatch("[a-f0-9]{48}", password):
        raise SystemExit("Unexpected generated password format")
    if not sql(f"SELECT 1 FROM pg_roles WHERE rolname='{db}'"):
        sql(f"CREATE ROLE {db} LOGIN PASSWORD '{password}'")
    if not sql(f"SELECT 1 FROM pg_database WHERE datname='{db}'"):
        sql(f"CREATE DATABASE {db} OWNER {db}")
    return f"postgresql://{db}:{password}@postgres-rw.data:5432/{db}"


def create_secret(name, data, update=False):
    import json

    kube(
        "apply" if update else "create",
        *(["--server-side", "--force-conflicts"] if update else []),
        "-f",
        "-",
        text=json.dumps(
            {
                "apiVersion": "v1",
                "kind": "Secret",
                "metadata": {"namespace": namespace, "name": name},
                "stringData": data,
            }
        ),
    )


def main(action, name):
    check_name(name)
    folder = Path("apps") / name
    if action == "create":
        shutil.copytree("examples/orders-api", folder, ignore=shutil.ignore_patterns("__pycache__"))
        config = folder / "app.yaml"
        config.write_text(
            config.read_text()
            .replace("orders-api", name)
            .replace("kafka: true", "kafka: false")
            .replace("valkey: true", "valkey: false")
        )
        print(f"Edit {config} then run make app-deploy NAME={name}")
        return
    helm = ["helm", "--kube-context", context, "-n", namespace]
    if action == "remove":
        run(*helm, "uninstall", name)
        return
    if action == "logs":
        kube("-n", namespace, "logs", "-f", "deployment/" + name, "--tail=100")
        return
    if name == "orders-api" and not folder.exists():
        folder = Path("examples/orders-api")
    config = folder / "app.yaml"
    app = yaml.safe_load(config.read_text())
    image = app["image"]
    if app["name"] != name or not re.fullmatch(r"[a-z0-9./_-]+:(?!latest$)[\w.-]+", image):
        raise SystemExit("Match NAME to app.yaml and specify a non-latest image tag")
    deps = app.get("dependencies", {})
    enabled = features()
    for dep in ("kafka", "valkey"):
        if deps.get(dep) and dep not in enabled:
            raise SystemExit(f"First run make enable SERVICE={dep}")
    run("helm", "lint", "charts/application", "-f", str(config))
    if (folder / "Dockerfile").exists():
        run("docker", "build", "--provenance=false", "-t", image, str(folder))
    image_id = run("docker", "image", "inspect", "-f", "{{.Id}}", image, capture=True)
    run("kind", "load", "docker-image", image, "--name", cluster)
    connections = {}
    if deps.get("postgres"):
        connections["DATABASE_URL"] = database(name)
    if deps.get("valkey"):
        password = quote(secret("valkey-credentials")["password"], safe="")
        connections["REDIS_URL"] = f"redis://default:{password}@valkey.data:6379/0"
    if connections:
        create_secret(name + "-connections", connections, update=True)
    if deps.get("kafka"):
        from data import topic

        topic(name + ".events")
    overrides = [] if "core" in enabled else ["--set", "observability.enabled=false"]
    run(
        *helm,
        "upgrade",
        "--install",
        name,
        "charts/application",
        "-f",
        str(config),
        "--set-string",
        "imageId=" + image_id,
        "--rollback-on-failure",
        "--wait",
        *overrides,
    )
    if app.get("ingress", {}).get("enabled", True):
        kube("-n", namespace, "wait", "--for=condition=Ready", f"certificate/{name}-tls", "--timeout=120s")
        print(f"https://{name}.k8s.localhost")


if __name__ == "__main__":
    main(sys.argv[1], os.getenv("NAME", ""))
