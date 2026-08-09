"""Helios asking a phone to do something.

The existing mesh runs one way: a paired device asks Helios to act on the PC. This is
the other direction, and it has a shape problem — a phone has no reachable port. It sits
behind carrier NAT, changes networks, and sleeps. Helios cannot connect *to* it.

So the device connects out and holds the line: it long-polls for work, does it, and
posts the result back. That inverts who dials without inverting who decides — Helios
still says what happens, the phone just asks "anything for me?".

What a device can do is what it *offered* at connect time, intersected with what the
user granted. A phone that offers `sms.send` and was not granted it is not asked.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

log = logging.getLogger(__name__)

# How long a device's long-poll waits before returning empty. Long enough that idle
# devices are not chattering, short enough that a dropped connection is noticed.
POLL_SECONDS = 25.0
# A job the phone never answers must not leave the caller waiting forever.
JOB_TIMEOUT = 90.0


@dataclass(slots=True)
class Job:
    action: str
    args: dict[str, Any]
    device_id: str
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    created: float = field(default_factory=time.time)
    future: asyncio.Future | None = None

    def to_json(self) -> dict[str, Any]:
        return {"id": self.id, "action": self.action, "args": self.args}


class JobQueue:
    """One queue per device, plus the futures waiting on their results."""

    def __init__(self) -> None:
        self._queues: dict[str, asyncio.Queue[Job]] = {}
        self._waiting: dict[str, Job] = {}
        # What each device says it can do. Advertised, not assumed: a phone without
        # Termux installed offers nothing, and Helios should know that rather than
        # queue work that will never be done.
        self._offers: dict[str, list[str]] = {}

    # ---- what a device can do ----------------------------------------------

    def declare(self, device_id: str, offers: list[str]) -> list[str]:
        cleaned = sorted({str(o).strip() for o in offers if str(o).strip()})[:64]
        self._offers[device_id] = cleaned
        log.info("%s offers %s", device_id, ", ".join(cleaned) or "nothing")
        return cleaned

    def offers(self, device_id: str) -> list[str]:
        return list(self._offers.get(device_id, []))

    def forget(self, device_id: str) -> None:
        self._offers.pop(device_id, None)
        self._queues.pop(device_id, None)

    # ---- asking ------------------------------------------------------------

    async def ask(
        self, device_id: str, action: str, args: dict[str, Any] | None = None,
        timeout: float = JOB_TIMEOUT,
    ) -> Any:
        """Queue a job for a device and wait for its answer."""
        offered = self._offers.get(device_id)
        if offered is not None and action not in offered:
            raise MeshJobError(
                f"that device does not offer '{action}'. It offers: "
                f"{', '.join(offered) or 'nothing'}"
            )

        job = Job(action=action, args=args or {}, device_id=device_id)
        job.future = asyncio.get_running_loop().create_future()
        self._waiting[job.id] = job
        self._queue_for(device_id).put_nowait(job)

        try:
            return await asyncio.wait_for(job.future, timeout=timeout)
        except asyncio.TimeoutError:
            raise MeshJobError(
                f"the device did not answer within {timeout:.0f}s. It may be asleep, "
                f"off this network, or the companion app is not running."
            ) from None
        finally:
            self._waiting.pop(job.id, None)

    # ---- the device's side --------------------------------------------------

    async def next_job(self, device_id: str, wait: float = POLL_SECONDS) -> Job | None:
        """Long-poll. Returns None when there is nothing, so the device reconnects."""
        try:
            return await asyncio.wait_for(self._queue_for(device_id).get(), timeout=wait)
        except asyncio.TimeoutError:
            return None

    def complete(self, job_id: str, result: Any = None, error: str = "") -> bool:
        job = self._waiting.get(job_id)
        if job is None or job.future is None or job.future.done():
            return False
        if error:
            job.future.set_exception(MeshJobError(error))
        else:
            job.future.set_result(result)
        return True

    def _queue_for(self, device_id: str) -> asyncio.Queue[Job]:
        queue = self._queues.get(device_id)
        if queue is None:
            # Bounded: a device that goes away must not let work pile up unbounded in
            # memory until someone notices.
            queue = asyncio.Queue(maxsize=32)
            self._queues[device_id] = queue
        return queue

    def pending(self, device_id: str) -> int:
        queue = self._queues.get(device_id)
        return queue.qsize() if queue else 0


class MeshJobError(Exception):
    """A job could not be sent or was not answered, phrased for the user."""


jobs = JobQueue()
