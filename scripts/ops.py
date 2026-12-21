"""Small, context-explicit helpers shared by the Make targets."""

import base64
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tomllib
from pathlib import Path

import yaml

cluster = os.getenv("CLUSTER_NAME", "local-dev")
context = os.getenv("KUBE_CONTEXT", f"kind-{cluster}")
profile = os.getenv("PROFILE", "auto")
optional = {"kafka", "clickhouse", "valkey"}
core = {"core", "mailpit"}
full = optional | {"garage", "nats", "temporal", "authentik", "openbao", "litellm", "argocd", "hoppscotch"}
profiles = {
    "baseline": optional | {"core", "policy"},
    "minimal": set(),
    "core": core,
    "full": core | {"policy"} | full,
}
platform = yaml.safe_load(Path("helmfile.yaml").read_text())
node = yaml.safe_load(Path("kind.yaml").read_text())["nodes"][0]


def run(*args, text=None, capture=False, check=True):
    result = subprocess.run(
        args, input=text, text=True, stdout=subprocess.PIPE if capture else None, check=check
    )
    return result.stdout.strip() if capture else result.returncode


def kube(*args, **kw):
    return run("kubectl", "--context", context, *args, **kw)


def get(resource, namespace="data", optional=False):
    flags = ["--ignore-not-found"] if optional else []
    output = kube("-n", namespace, "get", resource, "-o", "json", *flags, capture=True)
    return json.loads(output) if output else None


def apply(document):
    kube("apply", "-f", "-", text=json.dumps(document))


def secret(name, namespace="data"):
    return {k: base64.b64decode(v).decode() for k, v in get("secret/" + name, namespace)["data"].items()}


def features():
    if profile != "auto":
        if profile not in profiles:
            raise SystemExit("Unknown PROFILE=" + profile)
        return profiles[profile].copy()
    current = get("configmap/local-dev-features", optional=True)
    if not current:
        raise SystemExit("Run make up-minimal, up-core or up to initialise the profile.")
    return set(current["data"]["enabled"].split())


def record(enabled):
    apply(
        {
            "apiVersion": "v1",
            "kind": "ConfigMap",
            "metadata": {"name": "local-dev-features", "namespace": "data"},
            "data": {"enabled": " ".join(sorted(enabled))},
        }
    )


def doctor():
    errors = []
    for tool in ("docker", "openssl", "curl", "shasum"):
        if not shutil.which(tool):
            errors.append(f"Missing host command: {tool}")
    for tool in tomllib.loads(Path("mise.toml").read_text())["tools"]:
        if not shutil.which(tool):
            errors.append(f"Missing {tool} (run make setup)")
    if not errors:
        for cmd, minimum in [
            (("helm", "version", "--short"), (4, 0)),
            (("helmfile", "--version"), (1, 0)),
            (("bun", "--version"), (1, 4)),
            (("node", "--version"), (22, 13)),
            (("kind", "version"), (0, 33)),
        ]:
            output = run(*cmd, capture=True)
            print(output)
            if tuple(map(int, re.search(r"(\d+)\.(\d+)", output).groups())) < minimum:
                errors.append(f"Update {cmd[0]} to at least {minimum[0]}.{minimum[1]}")
        version = json.loads(run("kubectl", "version", "--client", "-o", "json", capture=True))[
            "clientVersion"
        ]
        if abs(int(version["minor"].rstrip("+")) - int(node["image"].split(".")[1])) > 1:
            errors.append("kubectl must be within one minor version of the pinned node")
        try:
            memory = int(run("docker", "info", "--format", "{{.MemTotal}}", capture=True)) / 2**30
        except (subprocess.CalledProcessError, ValueError):
            raise SystemExit(
                "Docker is unavailable. Start Rancher Desktop in Moby mode and check docker context ls."
            )
        required = {"minimal": 4, "core": 8, "full": 16}.get(profile, 10)
        print(f"Docker memory {memory:.1f} GiB (recommended {required} GiB)")
        if memory < required * 0.95:
            print("Warning: Docker memory below recommendation")
        if cluster not in run("kind", "get", "clusters", capture=True).splitlines():
            for mapping in node["extraPortMappings"]:
                with socket.socket() as sock:
                    if sock.connect_ex(("127.0.0.1", mapping["hostPort"])) == 0:
                        errors.append(f"Port {mapping['hostPort']} already in use")
    if errors:
        raise SystemExit("\n".join(errors))


def documents(path):
    for file in sorted(Path("manifests", path).glob("*.yaml")):
        yield from yaml.safe_load_all(file.read_text())


def reconcile(service, preview=False):
    import addons

    if service in addons.modules:
        return addons.deploy(service, preview)
    docs = list(documents(service))
    for doc in docs:
        if doc["kind"] == "Deployment" and doc["metadata"]["name"] in ("otel-lgtm", "valkey-admin"):
            template = doc["spec"]["template"]
            image = template["spec"]["containers"][0]["image"]
            digest = run("docker", "image", "inspect", "-f", "{{.Id}}", image, capture=True)
            if service == "observability":
                digest += Path("manifests/observability/grafana-dashboards.yaml").read_text()
            template["metadata"]["annotations"] = {
                "localdev/image-config": hashlib.sha256(digest.encode()).hexdigest()
            }
    if preview:
        return diff("-f", "-", text=yaml.safe_dump_all(docs))
    kube("apply", "-f", "-", text=yaml.safe_dump_all(docs))
    if service == "kafka":
        if get("kafka/kafka")["metadata"].get("annotations", {}).get("strimzi.io/pause-reconciliation"):
            kube("-n", "data", "annotate", "kafka/kafka", "strimzi.io/pause-reconciliation-")
        kube("-n", "data", "wait", "--for=condition=Ready", "kafka/kafka", "--timeout=420s")
    for doc in docs:
        if doc["kind"] in ("Deployment", "StatefulSet"):
            meta = doc["metadata"]
            kube(
                "-n",
                meta["namespace"],
                "rollout",
                "status",
                doc["kind"].lower() + "/" + meta["name"],
                "--timeout=300s",
            )


def toggle(enable):
    name = os.getenv("SERVICE")
    import addons

    if name not in optional | addons.modules:
        raise SystemExit("Specify SERVICE from " + ", ".join(sorted(optional | addons.modules)))
    if profile != "auto":
        raise SystemExit("Use PROFILE=auto to preserve the recorded feature set")
    current = features()
    if name in addons.modules:
        if enable:
            if name == "hoppscotch" and "mailpit" not in current:
                raise SystemExit("First run make enable SERVICE=mailpit")
            reconcile(name)
            current = features() | {name}
        elif name in current:
            addons.suspend(name)
            current.remove(name)
        record(current)
        return
    if enable:
        if name == "kafka" and not get("deployment/strimzi-cluster-operator", "kafka-system", optional=True):
            run("helmfile", "--kube-context", context, "--selector", "name=strimzi", "sync")
        if name == "valkey":
            run("make", "valkey-admin-image")
        run("./scripts/sync-data-secrets.sh")
        reconcile(name)
        current.add(name)
    elif name in current:
        if name == "kafka":
            # Pause the Kafka controller first. The PodSet is regenerated on resume.
            for claim in get("pvc")["items"]:
                if any(
                    ref["kind"] in ("StrimziPodSet", "Pod")
                    for ref in claim["metadata"].get("ownerReferences", [])
                ):
                    raise SystemExit("Refusing to suspend while a PVC depends on the broker pod or PodSet")
            kube(
                "-n", "data", "annotate", "kafka/kafka", "strimzi.io/pause-reconciliation=true", "--overwrite"
            )
            kube(
                "-n", "data", "wait", "--for=condition=ReconciliationPaused", "kafka/kafka", "--timeout=120s"
            )
            kube(
                "-n",
                "data",
                "delete",
                "strimzipodsets.core.strimzi.io/kafka-dual-role",
                "--ignore-not-found",
                "--timeout=120s",
            )
        for doc in documents(name):
            if doc["kind"] in ("Deployment", "StatefulSet"):
                kube(
                    "-n", "data", "scale", doc["kind"].lower() + "/" + doc["metadata"]["name"], "--replicas=0"
                )
        current.remove(name)
    record(current)


def reason(pod):
    status = pod.get("status", {})
    if status.get("phase") == "Succeeded":
        return ""
    if any(c["type"] == "Ready" and c["status"] == "True" for c in status.get("conditions", [])):
        return ""
    for item in status.get("initContainerStatuses", []) + status.get("containerStatuses", []):
        if "waiting" in item["state"]:
            return item["state"]["waiting"].get("reason", "Waiting")
    return next(
        (c["message"] for c in status.get("conditions", []) if c.get("message")),
        status.get("phase", "Pending"),
    )


def health(diagnose=False):
    pods = json.loads(kube("get", "pods", "-A", "-o", "json", capture=True))["items"]
    failures = []
    for pod in pods:
        meta = pod["metadata"]
        problem = reason(pod)
        if problem and not meta.get("deletionTimestamp"):
            print(meta["namespace"], meta["name"], problem, flush=True)
            failures.append(meta)
    print(f"{len(pods)} pods, {len(failures)} not ready", flush=True)
    issues = 0
    checks = ["certificates", "clusters.postgresql.cnpg.io"]
    if "kafka" in features():
        checks.append("kafkas.kafka.strimzi.io")
    for resource in checks:
        for item in json.loads(kube("get", resource, "-A", "-o", "json", capture=True))["items"]:
            ready = next(
                (c for c in item.get("status", {}).get("conditions", []) if c["type"] == "Ready"), {}
            )
            ok = ready.get("status") == "True"
            issues += int(not ok)
            print(item["kind"], item["metadata"]["name"], "ready" if ok else ready.get("message", "pending"))
    if diagnose:
        kube("get", "events", "-A", "--field-selector=type=Warning", "--sort-by=.lastTimestamp")
        for meta in failures:
            kube("logs", "-n", meta["namespace"], meta["name"], "--all-containers", "--tail=30", check=False)
    return len(failures) + issues


def resources():
    # Use the node's live statistics even when metrics-server or LGTM is absent.
    stats = json.loads(
        kube("get", "--raw", f"/api/v1/nodes/{cluster}-control-plane/proxy/stats/summary", capture=True)
    )
    specs = json.loads(kube("get", "pods", "-A", "-o", "json", capture=True))["items"]
    limits = {
        (p["metadata"]["uid"], c["name"]): c.get("resources", {})
        for p in specs
        for c in p["spec"]["containers"]
    }
    print("POD / CONTAINER   CPU (used/request/limit)   MEMORY (used/request/limit)")
    for pod in stats["pods"]:
        ref = pod["podRef"]
        for c in pod["containers"]:
            spec = limits.get((ref["uid"], c["name"]), {})

            def usage(kind, value, spec=spec):
                return "/".join([value] + [spec.get(k, {}).get(kind, "-") for k in ("requests", "limits")])

            print(
                ref["namespace"],
                ref["name"],
                c["name"],
                usage("cpu", str(c.get("cpu", {}).get("usageNanoCores", 0) // 10**6) + "m"),
                usage("memory", str(c.get("memory", {}).get("workingSetBytes", 0) // 2**20) + "Mi"),
            )
    for p in stats["pods"]:
        for v in p.get("volume", []):
            if v.get("pvcRef"):
                print(v["pvcRef"]["name"], v.get("usedBytes", 0) // 2**20, "Mi used")


def diff(*args, text=None):
    status = kube("diff", *args, text=text, check=False)
    if status not in (0, 1):
        raise SystemExit(status)


def preview():
    current = features()
    paths = ["postgres/postgres.yaml", "postgres/postgres-route.yaml", "cert-manager"]
    if "core" in current:
        paths.append("postgres/pgadmin.yaml")
        reconcile("observability", preview=True)
    if "policy" in current:
        paths.append("policies")
    for path in paths:
        diff("-f", "manifests/" + path)
    import addons

    for name in current & (optional | addons.modules):
        reconcile(name, preview=True)
    values = run(
        "helm",
        "--kube-context",
        context,
        "get",
        "values",
        "dashboard",
        "-n",
        "dashboard",
        "-o",
        "json",
        capture=True,
    )
    dashboard = run(
        "helm",
        "template",
        "dashboard",
        "charts/dashboard",
        "-n",
        "dashboard",
        "--no-hooks",
        "-f",
        "-",
        text=values,
        capture=True,
    )
    resources = [d for d in yaml.safe_load_all(dashboard) if d]
    for doc in resources:
        if doc["kind"] not in ("ClusterRoleBinding", "ClusterRole"):
            doc["metadata"].setdefault("namespace", "dashboard")
    diff("-f", "-", text=yaml.safe_dump_all(resources))


def main(command):
    if command == "doctor":
        doctor()
    elif command == "record":
        previous = get("configmap/local-dev-features", optional=True)
        existing = set(previous["data"]["enabled"].split()) if previous else set()
        # Smaller profiles are additive on existing clusters. Keep installed modules visible.
        record(existing | features())
    elif command == "features":
        print(" ".join(sorted(features())))
    elif command == "observability":
        reconcile(command)
    elif command == "mailpit":
        reconcile("mailpit")
    elif command == "forward":
        from addons import tcp

        name = os.getenv("SERVICE")
        if name == "nats-monitor" and "nats" in features():
            return kube("-n", "data", "port-forward", "--address", "127.0.0.1", "deployment/nats", "8222")
        if name not in tcp or name not in features():
            raise SystemExit("Choose an enabled SERVICE from " + ", ".join(tcp))
        kube("-n", "data", "port-forward", "--address", "127.0.0.1", "svc/" + name, str(tcp[name]))
    elif command == "full":
        # Several services provision roles and databases during bootstrap.
        kube("-n", "data", "wait", "--for=condition=Ready", "cluster/postgres", "--timeout=420s")
        for service in sorted(full):
            reconcile(service)
    elif command in ("enable", "disable"):
        toggle(command == "enable")
    elif command in ("health", "diagnose"):
        if health(command == "diagnose"):
            sys.exit(1)
    elif command == "resources":
        resources()
    elif command == "diff":
        preview()
    elif command == "versions":
        print("Pinned", node["image"])
        for item in platform["releases"]:
            print(item["chart"], item["version"])
        if Path(os.environ["KUBECONFIG"]).exists():
            kube("get", "nodes")
            run("helm", "--kube-context", context, "list", "-A")
            kube(
                "get",
                "pods",
                "-A",
                "-o",
                "custom-columns=POD:.metadata.name,IMAGES:.spec.containers[*].image",
            )
    else:
        import addons

        enabled = features() | {"postgres"}
        addons.display(enabled, command)
        for name, ports in {
            "postgres": [5432],
            "clickhouse": [8123, 9000],
            "kafka": [9094],
            "valkey": [6379],
        }.items():
            if name in enabled and command == "ports":
                for port in ports:
                    print(f"{name}.k8s.localhost:{port}")
        if command == "credentials":
            for name in ["postgres", "pgadmin", "clickhouse", "valkey"]:
                if name in enabled or (name == "pgadmin" and "core" in enabled):
                    d = secret("postgres-app" if name == "postgres" else name + "-credentials")
                    print(name, d.get("username", "admin@local.dev"), d["password"])


if __name__ == "__main__":
    main(sys.argv[1])
