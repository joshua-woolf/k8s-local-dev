"""One embedded worker for the local demo. Run separate workers in larger deployments."""

import asyncio
import json
import os
import smtplib
import threading
from datetime import timedelta
from email.message import EmailMessage

import boto3
import nats
import requests
from botocore.config import Config
from opentelemetry import trace
from temporalio import activity, workflow
from temporalio.client import Client
from temporalio.common import RetryPolicy
from temporalio.worker import Worker

env = os.environ
loop = asyncio.new_event_loop()
client = None
nc = None
tracer = trace.get_tracer(__name__)


def invoice(order):
    with tracer.start_as_current_span("prepare invoice") as span:
        span.set_attribute("order.id", order)
        text = f"Invoice for order {order}"
        if "OPENAI_BASE_URL" in env:
            response = requests.post(
                env["OPENAI_BASE_URL"] + "/chat/completions",
                headers={"Authorization": "Bearer " + env["OPENAI_API_KEY"]},
                json={
                    "model": env["OPENAI_MODEL"],
                    "messages": [
                        {"role": "user", "content": f"Write a short confirmation for order {order}."}
                    ],
                    "max_tokens": 24,
                },
                timeout=45,
            )
            response.raise_for_status()
            text += "\n" + response.json()["choices"][0]["message"]["content"]
        key = f"invoices/{order}.txt"
        if "S3_BUCKET" in env:
            config = Config(
                signature_version="s3v4",
                s3={"addressing_style": "path"},
                request_checksum_calculation="when_required",
            )
            boto3.client("s3", config=config).put_object(
                Bucket=env["S3_BUCKET"], Key=key, Body=text.encode(), ContentType="text/plain"
            )
            public = boto3.client("s3", config=config, endpoint_url=env["S3_PUBLIC_ENDPOINT"])
            text += "\n" + public.generate_presigned_url(
                "get_object", Params={"Bucket": env["S3_BUCKET"], "Key": key}, ExpiresIn=900
            )
        if "SMTP_HOST" in env:
            msg = EmailMessage()
            msg["From"] = "orders@example.test"
            msg["To"] = "customer@example.test"
            msg["Subject"] = f"Order {order} confirmed"
            msg.set_content(text)
            with smtplib.SMTP(env["SMTP_HOST"], int(env["SMTP_PORT"]), timeout=10) as smtp:
                smtp.send_message(msg)


async def deliver(order):
    await asyncio.to_thread(invoice, order)
    if nc:
        await nc.jetstream().publish(
            env["NATS_SUBJECT"],
            json.dumps({"id": order, "status": "confirmed"}).encode(),
            headers={"Nats-Msg-Id": f"order-{order}"},
        )


async def respond(msg):
    try:
        await deliver(int(msg.data))
        await msg.respond(b"ok")
    except Exception as error:
        print("Delivery failed", type(error).__name__)
        await msg.respond(b"failed")


@activity.defn
async def confirm(order: int) -> int:
    if nc:
        ack = await nc.request("work." + env["NATS_SUBJECT"], str(order).encode(), timeout=60)
        if ack.data != b"ok":
            raise RuntimeError("Invoice delivery failed")
    else:
        await deliver(order)
    return order


@workflow.defn(sandboxed=False)
class Order:
    @workflow.run
    async def run(self, order: int) -> int:
        return await workflow.execute_activity(
            confirm,
            order,
            start_to_close_timeout=timedelta(seconds=75),
            retry_policy=RetryPolicy(maximum_attempts=3),
        )


async def startup():
    global nc, client
    if "NATS_URL" in env:
        nc = await nats.connect(env["NATS_URL"], user=env["NATS_USER"], password=env["NATS_PASSWORD"])
        await nc.subscribe("work." + env["NATS_SUBJECT"], queue="invoices", cb=respond)
        await nc.flush()
    if "TEMPORAL_ADDRESS" in env:
        client = await Client.connect(env["TEMPORAL_ADDRESS"], namespace=env["TEMPORAL_NAMESPACE"])
        worker = Worker(
            client, task_queue=env["TEMPORAL_TASK_QUEUE"], workflows=[Order], activities=[confirm]
        )
        await worker.run()


def start():
    def serve():
        loop.create_task(startup()).add_done_callback(worker_done)
        loop.run_forever()

    def worker_done(task):
        if task.exception():
            print("Worker failed", type(task.exception()).__name__)
            os._exit(1)

    threading.Thread(target=serve, daemon=True).start()


def ready():
    return ("NATS_URL" not in env or nc is not None and nc.is_connected) and (
        "TEMPORAL_ADDRESS" not in env or client is not None
    )


def submit(order):
    if client:
        operation = client.start_workflow(
            Order.run, order, id=f"order-{order}", task_queue=env["TEMPORAL_TASK_QUEUE"]
        )
    else:
        operation = confirm(order)
    asyncio.run_coroutine_threadsafe(operation, loop).result(timeout=70)
