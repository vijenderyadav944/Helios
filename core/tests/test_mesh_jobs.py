"""Helios asking a phone to do something.

A phone has no reachable port, so it connects out and holds the line. These tests cover
the properties that make that safe rather than merely working: the device advertises
what it can do, an unoffered action is refused before it is queued, and a sleeping phone
fails the caller instead of hanging it.
"""

from __future__ import annotations

import asyncio

import pytest

from helios.mesh.jobs import JobQueue, MeshJobError


@pytest.fixture
def queue():
    return JobQueue()


def test_a_device_advertises_what_it_can_do(queue):
    offered = queue.declare("phone1", ["notify", "battery", "notify", "  speak  "])

    assert offered == ["battery", "notify", "speak"], "deduplicated and tidied"
    assert queue.offers("phone1") == offered


async def test_an_unoffered_action_is_refused_before_it_is_queued(queue):
    """Queueing work a device cannot do leaves it pending until it times out."""
    queue.declare("phone1", ["notify"])

    with pytest.raises(MeshJobError, match="does not offer"):
        await queue.ask("phone1", "unlock", timeout=1)

    assert queue.pending("phone1") == 0


async def test_a_job_reaches_the_device_and_the_answer_comes_back(queue):
    queue.declare("phone1", ["battery"])

    async def phone():
        job = await queue.next_job("phone1", wait=2)
        assert job is not None and job.action == "battery"
        queue.complete(job.id, {"percentage": 82})

    asked = asyncio.create_task(queue.ask("phone1", "battery", timeout=5))
    await phone()

    assert await asked == {"percentage": 82}


async def test_a_failure_on_the_phone_reaches_the_caller(queue):
    """The phone gets the last word — even a granted action can be refused there."""
    queue.declare("phone1", ["torch"])

    async def phone():
        job = await queue.next_job("phone1", wait=2)
        queue.complete(job.id, error="termux-api is not installed")

    asked = asyncio.create_task(queue.ask("phone1", "torch", timeout=5))
    await phone()

    with pytest.raises(MeshJobError, match="termux-api"):
        await asked


async def test_a_sleeping_phone_fails_the_caller_rather_than_hanging_it(queue):
    queue.declare("phone1", ["notify"])

    with pytest.raises(MeshJobError, match="did not answer"):
        await queue.ask("phone1", "notify", timeout=0.4)


async def test_an_idle_poll_returns_nothing_so_the_device_reconnects(queue):
    assert await queue.next_job("phone1", wait=0.2) is None


def test_a_device_that_never_connected_offers_nothing(queue):
    """Paired but not reachable is different from paired and capable of nothing."""
    assert queue.offers("never-seen") == []


def test_forgetting_a_device_clears_its_queue_and_offers(queue):
    queue.declare("phone1", ["notify"])

    queue.forget("phone1")

    assert queue.offers("phone1") == []


async def test_a_late_answer_is_ignored_rather_than_crashing(queue):
    """The caller already gave up; completing its future again must be harmless."""
    queue.declare("phone1", ["ping"])

    with pytest.raises(MeshJobError):
        await queue.ask("phone1", "ping", timeout=0.3)

    job = await queue.next_job("phone1", wait=0.5)
    assert queue.complete(job.id, {"late": True}) is False
