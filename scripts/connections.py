"""Application configuration, including resources retained across Helm uninstalls."""

import asyncio
import os
import re
import subprocess
from contextlib import asynccontextmanager

import boto3
import nats
from addons import forward
from botocore.config import Config
from nats.js.errors import NotFoundError
from ops import context, secret

services = {
    "kafka": "kafka",
    "valkey": "valkey",
    "s3": "garage",
    "smtp": "mailpit",
    "temporal": "temporal",
    "nats": "nats",
    "oidc": "authentik",
    "ai": "litellm",
    "openbao": "openbao",
}


def check(deps, enabled, ingress):
    for key, value in deps.items():
        if key not in services and key != "postgres" or not isinstance(value, bool):
            raise SystemExit("Unknown or non-boolean dependency: " + key)
        if value and key in services and services[key] not in enabled:
            raise SystemExit("First run make enable SERVICE=" + services[key])
    if deps.get("oidc") and not ingress:
        raise SystemExit("OIDC requires an HTTPS callback. Enable ingress first.")


def garage(*args, missing=None):
    # Only a definite 404 permits creation. Do not log successful key material.
    result = subprocess.run(
        ["kubectl", "--context", context, "-n", "data", "exec", "deploy/garage", "--", "/garage", *args],
        text=True,
        capture_output=True,
    )
    if result.returncode:
        if missing and missing + " (404)" in result.stderr:
            return None
        raise SystemExit("Garage command failed: " + result.stderr.strip())
    return result.stdout.strip()


def bucket(app):
    name = "local-" + app
    if garage("bucket", "info", name, missing="NoSuchBucket") is None:
        garage("bucket", "create", name)
    access = garage("key", "info", "--key-id", name, missing="NoSuchAccessKey")
    if access is None:
        garage("key", "create", name)
        access = garage("key", "info", "--key-id", name)
    if not re.fullmatch("GK[a-f0-9]{24}", access):
        raise SystemExit("Invalid Garage key ID")
    garage("bucket", "allow", "--read", "--write", name, "--key", access)
    # The local object browser may inspect app objects, but cannot overwrite them.
    garage("bucket", "allow", "--read", name, "--key", secret("garage-credentials")["access"])
    return {
        "AWS_ACCESS_KEY_ID": access,
        "AWS_SECRET_ACCESS_KEY": garage("key", "info", "--secret-key", access),
        "AWS_DEFAULT_REGION": "garage",
        "AWS_ENDPOINT_URL_S3": "http://garage.data:3900",
        "S3_PUBLIC_ENDPOINT": "https://s3.k8s.localhost",
        "S3_BUCKET": name,
    }


def s3(app=None):
    if app:
        creds = bucket(app)
        access, key = creds["AWS_ACCESS_KEY_ID"], creds["AWS_SECRET_ACCESS_KEY"]
    else:
        creds = secret("garage-credentials")
        access, key = creds["access"], creds["secret"]
    return boto3.client(
        "s3",
        endpoint_url="https://s3.k8s.localhost",
        region_name="garage",
        aws_access_key_id=access,
        aws_secret_access_key=key,
        verify=os.environ["CA_ROOT"] + "/rootCA.pem",
        config=Config(
            signature_version="s3v4",
            s3={"addressing_style": "path"},
            request_checksum_calculation="when_required",
        ),
    )


@asynccontextmanager
async def broker():
    with forward("nats") as port:
        creds = secret("nats-credentials")
        client = await nats.connect(
            f"nats://127.0.0.1:{port}",
            user=creds["username"],
            password=creds["password"],
            max_reconnect_attempts=2,
            connect_timeout=4,
        )
        try:
            yield client
        finally:
            await client.close()


async def stream(app):
    async with broker() as client:
        js = client.jetstream()
        name = "local-" + app
        subjects = ["local." + app + ".>"]
        try:
            info = await js.stream_info(name)
        except NotFoundError:
            await js.add_stream(name=name, subjects=subjects, max_bytes=64 * 1024**2)
        else:
            if info.config.subjects != subjects:
                raise SystemExit("Existing JetStream subject conflict for " + name)


def provision(name, deps):
    from platform_services import ai_key, app_token, namespace

    values = {}
    if deps.get("smtp"):
        values.update(SMTP_HOST="mailpit.data", SMTP_PORT="1025")
    if deps.get("s3"):
        values.update(bucket(name))
    if deps.get("nats"):
        asyncio.run(stream(name))
        creds = secret("nats-credentials")
        values.update(
            NATS_URL="nats://nats.data:4222",
            NATS_USER=creds["username"],
            NATS_PASSWORD=creds["password"],
            NATS_SUBJECT="local." + name + ".events",
        )
    if deps.get("temporal"):
        namespace("local-" + name)
        values.update(
            TEMPORAL_ADDRESS="temporal.data:7233",
            TEMPORAL_NAMESPACE="local-" + name,
            TEMPORAL_TASK_QUEUE=name,
        )
    if deps.get("oidc"):
        from identity import client

        values.update(client(name))
    if deps.get("openbao"):
        values.update(
            BAO_ADDR="http://openbao.data:8200",
            BAO_TOKEN=app_token(name),
            BAO_SECRET_PATH="local/data/" + name,
        )
    if deps.get("ai"):
        values.update(
            OPENAI_BASE_URL="http://litellm.data:4000/v1", OPENAI_API_KEY=ai_key(name), OPENAI_MODEL="local"
        )
    return values
