"""Exercise a durable task queue and a retry with a fresh worker for each check."""

import asyncio
import logging
import secrets
from datetime import timedelta

from addons import forward
from temporalio import activity, workflow
from temporalio.client import Client
from temporalio.common import RetryPolicy
from temporalio.exceptions import ApplicationError
from temporalio.worker import Worker


@activity.defn
async def transient_failure() -> int:
    attempt = activity.info().attempt
    if attempt == 1:
        raise ApplicationError("Expected transient test failure")
    return attempt


@workflow.defn(sandboxed=False)
class RecoveryCheck:
    @workflow.run
    async def run(self) -> int:
        return await workflow.execute_activity(
            transient_failure,
            start_to_close_timeout=timedelta(seconds=5),
            retry_policy=RetryPolicy(maximum_attempts=2),
        )


async def check():
    # The simulated first failure is expected and recorded in workflow history.
    logging.getLogger("temporalio.activity").setLevel(logging.ERROR)
    queue = "smoke-" + secrets.token_hex(8)
    with forward("temporal") as port:
        client = await Client.connect(f"127.0.0.1:{port}")
        # Submit while no worker is available. A fresh worker must pick up the pending task.
        handle = await client.start_workflow(
            RecoveryCheck.run, id=queue, task_queue=queue, execution_timeout=timedelta(minutes=1)
        )
        async with Worker(
            client, task_queue=queue, workflows=[RecoveryCheck], activities=[transient_failure]
        ):
            if await asyncio.wait_for(handle.result(), 60) != 2:
                raise SystemExit("Temporal did not retry the failed activity")
    print("Temporal processed a queued workflow and retried the activity")


if __name__ == "__main__":
    asyncio.run(check())
