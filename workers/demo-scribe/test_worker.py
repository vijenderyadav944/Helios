"""Tests for Demo Scribe. No Helios, no daemon, no model spend."""

from helios_worker.testing import fake_context

from worker import DemoScribe


async def test_it_asks_rather_than_guessing():
    from helios_worker.messages import TaskRequest

    outcome = await DemoScribe().on_task(fake_context(), TaskRequest(goal=""))

    assert outcome.kind == "question"
