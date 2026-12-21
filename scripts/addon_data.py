"""Protocol tests and logical transfers for development storage and messaging."""

import asyncio
import base64
import json
import os
import secrets
import smtplib
import ssl
from email.message import EmailMessage
from urllib.error import HTTPError
from urllib.request import urlopen

from addons import forward
from apps import check_name
from connections import broker, s3, stream
from nats.js.api import StreamConfig
from nats.js.errors import NotFoundError
from ops import kube, secret
from platform_services import ai_key, api, bao, wait_for

marker = "localdev-fixture"


def require(value, label):
    if not value:
        raise SystemExit("Failed: " + label)


def check_mail():
    token = secrets.token_hex(12)
    msg = EmailMessage()
    msg["From"] = "test@example.test"
    msg["To"] = "mailbox@example.test"
    msg["Subject"] = token
    msg.set_content("Mailpit smoke " + token)
    with forward("mailpit") as port, smtplib.SMTP("127.0.0.1", port, timeout=10) as client:
        client.send_message(msg)
    headers = {
        "Authorization": "Basic " + base64.b64encode(secret("mailpit-credentials")["auth"].encode()).decode()
    }

    def received():
        messages = api("mail", "/api/v1/search?query=" + token, headers=headers)["messages"]
        if not messages:
            return False
        message = api("mail", "/api/v1/message/" + messages[0]["ID"], headers=headers)
        return token in message["Text"]

    wait_for(received, "SMTP message body")


async def check_nats(mode):
    if mode != "verify":
        await stream("fixture")
    async with broker() as client:
        js = client.jetstream()
        if mode == "smoke":
            inbox = client.new_inbox()

            async def reply(msg):
                await msg.respond(msg.data)

            await client.subscribe(inbox, cb=reply)
            require((await client.request(inbox, b"ping", timeout=4)).data == b"ping", "NATS request/reply")
            msg = secrets.token_bytes(16)
            ack = await js.publish("local.fixture.check", msg)
            require((await js.get_msg(ack.stream, seq=ack.seq)).data == msg, "JetStream read")
            await js.delete_msg(ack.stream, ack.seq)
        else:
            if mode == "seed":
                await js.publish("local.fixture.seed", marker.encode())
            require(
                (await js.get_msg("local-fixture", subject="local.fixture.seed")).data == marker.encode(),
                "JetStream fixture",
            )


def check(mode, enabled):
    if "garage" in enabled:
        store = s3()
        obj = {"Bucket": "development", "Key": secrets.token_hex(12) if mode == "smoke" else marker}
        if mode != "verify":
            store.put_object(**obj, Body=marker.encode())
        require(store.get_object(**obj)["Body"].read() == marker.encode(), "Garage read")
        if mode == "smoke":
            tls = ssl.create_default_context(cafile=os.environ["CA_ROOT"] + "/rootCA.pem")
            with urlopen(
                store.generate_presigned_url("get_object", Params=obj, ExpiresIn=30), context=tls, timeout=10
            ) as result:
                require(result.read() == marker.encode(), "signed object")
            store.delete_object(**obj)
    if "nats" in enabled:
        asyncio.run(check_nats(mode))
    if mode != "smoke":
        return
    if "mailpit" in enabled:
        check_mail()
    if "temporal" in enabled:
        import workflow_check

        asyncio.run(workflow_check.check())
        require(
            any(
                row["namespaceInfo"]["name"] == "default"
                for row in api("temporal", "/api/v1/namespaces")["namespaces"]
            ),
            "Temporal namespace",
        )
    if "authentik" in enabled:
        from identity import client

        issuer = client("smoke")["OIDC_ISSUER"]
        require(
            api("auth", "/application/o/local-smoke/.well-known/openid-configuration")["issuer"] == issuer,
            "OIDC issuer",
        )
    if "openbao" in enabled:
        require(not bao("sys/seal-status")["sealed"], "OpenBao sealed, re-enable openbao")
        from platform_services import app_token

        token = app_token("smoke")
        admin = secret("openbao-credentials")["token"]
        path = "smoke/" + secrets.token_hex(12)
        try:
            bao("local/data/" + path, {"data": {"value": "probe"}}, admin)
            require(
                bao("local/data/" + path, token=token)["data"]["data"]["value"] == "probe", "OpenBao KV read"
            )
        finally:
            bao("local/metadata/" + path, token=admin, method="DELETE")
        try:
            bao("sys/mounts", token=token)
        except HTTPError as exc:
            require(exc.code == 403, "OpenBao permission")
        else:
            raise SystemExit("Application token has admin access")
        finally:
            bao("auth/token/revoke-self", {}, token)
    if "litellm" in enabled:
        key = ai_key("smoke")
        require(any(m["id"] == "local" for m in api("ai", "/v1/models", token=key)["data"]), "LiteLLM models")
        if os.getenv("TEST_AI") == "1":
            result = api(
                "ai",
                "/v1/chat/completions",
                {"model": "local", "messages": [{"role": "user", "content": "Hello"}], "max_tokens": 8},
                key,
            )
            require(result["choices"], "Ollama generation")
    if "argocd" in enabled:
        require(api("argocd", "/api/version")["Version"], "Argo CD")
    if "hoppscotch" in enabled:
        require(
            api("api-tools", "/backend/graphql", {"query": "{ __typename }"})["data"]["__typename"]
            == "Query",
            "Hoppscotch",
        )


def buckets(store):
    return [
        b["Name"]
        for b in store.list_buckets()["Buckets"]
        if b["Name"] == "development" or b["Name"].startswith("local-")
    ]


def dump_objects(folder):
    store = s3()
    index = {}
    count = 0
    for bucket in buckets(store):
        index[bucket] = []
        for page in store.get_paginator("list_objects_v2").paginate(Bucket=bucket):
            for item in page.get("Contents", []):
                obj = store.get_object(Bucket=bucket, Key=item["Key"])
                props = {
                    k: obj[k]
                    for k in (
                        "ContentType",
                        "ContentDisposition",
                        "CacheControl",
                        "ContentEncoding",
                        "Metadata",
                    )
                    if k in obj
                }
                with (folder / f"object-{count}").open("xb") as out:
                    for chunk in obj["Body"].iter_chunks(1024**2):
                        out.write(chunk)
                index[bucket].append([item["Key"], count, props])
                count += 1
    (folder / "objects.json").write_text(json.dumps(index))


def recover_objects(folder, preview):
    store = s3()
    index = json.loads((folder / "objects.json").read_text())
    existing = buckets(store)
    for name, items in index.items():
        if name != "development":
            require(name.startswith("local-"), "bucket prefix")
            check_name(name[6:])
        if preview:
            require(
                name not in existing
                or (
                    name == "development"
                    and not store.list_objects_v2(Bucket=name, MaxKeys=1).get("Contents")
                ),
                "Garage destination must be empty",
            )
            continue
        writer = store if name == "development" else s3(name[6:])
        for key, number, props in items:
            with (folder / f"object-{int(number)}").open("rb") as body:
                writer.put_object(Bucket=name, Key=key, Body=body, **props)


async def streams(js):
    offset = 0
    while batch := await js.streams_info(offset=offset):
        for item in batch:
            yield item
        offset += len(batch)


async def transfer_streams(folder, mode):
    path = folder / "streams.jsonl"
    async with broker() as client:
        js = client.jetstream()
        if mode == "backup":
            with path.open("x") as out:
                async for info in streams(js):
                    name = info.config.name
                    out.write(json.dumps({"config": info.config.as_dict()}) + "\n")
                    for seq in range(max(1, info.state.first_seq), info.state.last_seq + 1):
                        try:
                            msg = await js.get_msg(name, seq=seq)
                        except NotFoundError:
                            continue
                        out.write(
                            json.dumps(
                                {
                                    "subject": msg.subject,
                                    "headers": msg.headers,
                                    "data": base64.b64encode(msg.data or b"").decode(),
                                }
                            )
                            + "\n"
                        )
            return
        if mode == "preview":
            existing = {i.config.name async for i in streams(js)}
        with path.open() as rows:
            for line in rows:
                row = json.loads(line)
                if "config" in row:
                    config = StreamConfig.from_response(row["config"])
                    if mode == "preview":
                        require(config.name not in existing, "JetStream destination conflict")
                    else:
                        await js.add_stream(config=config)
                elif mode == "restore":
                    await js.publish(row["subject"], base64.b64decode(row["data"]), headers=row["headers"])


def transfer(folder, mode, enabled):
    if "garage" in enabled:
        if mode == "backup":
            dump_objects(folder)
        else:
            recover_objects(folder, mode == "preview")
    if "nats" in enabled:
        asyncio.run(transfer_streams(folder, mode))


async def verify_delivery(order, workflow):
    if workflow:
        from temporalio.client import Client

        with forward("temporal") as port:
            client = await Client.connect(f"127.0.0.1:{port}", namespace="local-orders-api")
            handle = client.get_workflow_handle("order-" + str(order))
            result = await asyncio.wait_for(handle.result(), timeout=180)
            require(result == order, "Temporal order workflow")
    async with broker() as client:
        message = await client.jetstream().get_msg("local-orders-api", subject="local.orders-api.events")
        require(json.loads(message.data) == {"id": order, "status": "confirmed"}, "order confirmation event")
    obj = s3().get_object(Bucket="local-orders-api", Key=f"invoices/{order}.txt")
    require(obj["Body"].read().startswith(f"Invoice for order {order}".encode()), "order invoice")
    auth = base64.b64encode(secret("mailpit-credentials")["auth"].encode()).decode()
    headers = {"Authorization": "Basic " + auth}

    def delivered():
        messages = api("mail", "/api/v1/search?query=confirmed", headers=headers)["messages"]
        return any(item["Subject"] == f"Order {order} confirmed" for item in messages)

    wait_for(delivered, "confirmation mail. After a restore, submit a fresh order", attempts=5)
    print("Verified order", order, "through JetStream, Garage and Mailpit")


if __name__ == "__main__":
    number = int(
        kube(
            "-n",
            "data",
            "exec",
            "postgres-1",
            "--",
            "psql",
            "-U",
            "postgres",
            "-d",
            "local_orders_api",
            "-XqAtc",
            "SELECT max(id) FROM orders",
            capture=True,
        )
    )
    asyncio.run(verify_delivery(number, os.getenv("ORDERS_DEMO") == "1"))
