"""Validate native resources strictly and use the installed chart versions' CRDs."""

import json
import subprocess
import sys
from pathlib import Path
from urllib.request import urlopen

import yaml
from jsonschema import Draft7Validator


def normalise(schema):
    if not isinstance(schema, dict):
        return schema
    schema = dict(schema)
    props = schema.get("properties")
    if props:
        schema["properties"] = {k: normalise(v) for k, v in props.items()}
        if not schema.get("x-kubernetes-preserve-unknown-fields"):
            schema.setdefault("additionalProperties", False)
    for key in ("items", "additionalProperties"):
        if key in schema:
            schema[key] = normalise(schema[key])
    if schema.get("nullable") and isinstance(schema.get("type"), str):
        schema["type"] = [schema["type"], "null"]
    return schema


def validate(documents, version):
    schemas = {}
    templates = set()
    for doc in documents:
        if doc["kind"] == "CustomResourceDefinition":
            spec = doc["spec"]
            for v in spec["versions"]:
                if v["served"]:
                    schemas[(spec["group"] + "/" + v["name"], spec["names"]["kind"])] = v["schema"][
                        "openAPIV3Schema"
                    ]
        if doc["kind"] == "ConstraintTemplate":
            templates.add(doc["spec"]["crd"]["spec"]["names"]["kind"])
    spec = Path(f".rendered/apiextensions-{version}.json")
    if not spec.exists():
        url = f"https://raw.githubusercontent.com/kubernetes/kubernetes/v{version}/api/openapi-spec/v3/apis__apiextensions.k8s.io__v1_openapi.json"
        with urlopen(url, timeout=30) as response:
            spec.write_bytes(response.read())
    definitions = json.loads(spec.read_text())["components"]
    crd = Draft7Validator(
        {
            "components": definitions,
            "$ref": "#/components/schemas/io.k8s.apiextensions-apiserver.pkg.apis.apiextensions.v1.CustomResourceDefinition",
        }
    )
    native = []
    for doc in documents:
        key = doc["apiVersion"], doc["kind"]
        if key == ("apiextensions.k8s.io/v1", "CustomResourceDefinition"):
            crd.validate(doc)
        elif key in schemas:
            Draft7Validator(normalise(schemas[key])).validate(doc)
        elif key[0] == "constraints.gatekeeper.sh/v1beta1":
            # Gatekeeper generates these CRDs in-cluster from ConstraintTemplates.
            if (
                key[1] not in templates
                or doc["spec"]["enforcementAction"] != "warn"
                or not doc["spec"]["match"]
            ):
                raise ValueError(f"Unknown or unsafe Gatekeeper constraint {key}")
        else:
            native.append(doc)
    print(f"Checked {len(documents) - len(native)} custom resources and constraints", flush=True)
    subprocess.run(
        ["kubeconform", "-kubernetes-version", version, "-strict", "-summary", "-cache", ".rendered"],
        input="\n---\n".join(json.dumps(doc) for doc in native),
        text=True,
        check=True,
    )


if __name__ == "__main__":
    paths = list(Path("manifests").rglob("*.yaml")) + [
        Path(".rendered", name + ".yaml") for name in ("platform", "dashboard", "application")
    ]
    from addons import directory, render
    from ops import run
    from platform_services import argo_args

    for spec in sorted(directory.glob("*.yaml")):
        run("helm", "lint", "charts/addon", "-f", str(spec))
        target = Path(".rendered", "addon-" + spec.name)
        target.write_text(render(spec.stem))
        paths.append(target)
    argo = run("helm", "template", "argocd", *argo_args, "--kube-version", sys.argv[1], capture=True)
    paths.append(Path("examples/gitops/application.yaml"))
    docs = [d for path in paths for d in yaml.load_all(path.read_text(), Loader=yaml.CSafeLoader) if d]
    docs.extend(d for d in yaml.load_all(argo, Loader=yaml.CSafeLoader) if d)
    validate(docs, sys.argv[1])
