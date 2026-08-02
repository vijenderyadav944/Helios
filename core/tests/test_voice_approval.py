"""Approvals raised during a spoken turn must be askable aloud.

The bug: `plan.approval` was published with no correlation id, so the Voice agent could
not tell the turn had begun by speaking. It stayed silent, the user heard nothing, and
the plan sat until the 180-second timeout declined it on their behalf.

The correlation id is the only thread linking "this began by voice" to "this needs
approval", so these tests assert it survives every hop.
"""

from __future__ import annotations

import asyncio

import pytest

from helios.agents.planner import PlannerAgent
from helios.bus import bus
from helios.config import PermissionConfig, Settings
from helios.permissions import ActionRequest, PermissionEngine, PermissionDenied
from helios.voice import pipeline as voice_pipeline


@pytest.fixture
def planner():
    return PlannerAgent()


def _plan(planner, steps, goal="do the thing"):
    return planner._validate(goal, {"intent": "plan", "rationale": "", "steps": steps})


async def test_plan_approval_carries_the_correlation_id(planner):
    """Without this the Voice agent cannot tell the turn began by speaking."""
    seen: list[str | None] = []

    async def collect(event):
        seen.append(event.correlation_id)

    unsubscribe = bus.subscribe("plan.approval", collect)
    try:
        plan = _plan(
            planner,
            [{"skill": "write_file", "args": {"path": "C:/x.txt", "content": "y"}, "why": "a"}],
        )
        assert plan.needs_approval, "a level 2 plan should need approval"

        task = asyncio.create_task(
            planner.request_approval(plan, timeout=5.0, correlation_id="voice-turn-1")
        )
        await asyncio.sleep(0.1)
        planner.resolve(plan.id, True)
        await task
    finally:
        unsubscribe()

    assert seen == ["voice-turn-1"]


async def test_plan_expiry_carries_it_too(planner):
    """A turn that times out must be traceable to the turn it belonged to."""
    seen: list[str | None] = []

    async def collect(event):
        seen.append(event.correlation_id)

    unsubscribe = bus.subscribe("plan.expired", collect)
    try:
        plan = _plan(
            planner,
            [{"skill": "write_file", "args": {"path": "C:/x.txt", "content": "y"}, "why": "a"}],
        )
        approved = await planner.request_approval(
            plan, timeout=0.05, correlation_id="voice-turn-2"
        )
    finally:
        unsubscribe()

    assert approved is False
    assert seen == ["voice-turn-2"]


async def test_permission_prompt_carries_the_correlation_id(tmp_path, monkeypatch):
    from helios.permissions import audit as audit_module
    from helios.permissions import audit_log

    monkeypatch.setattr(audit_log, "path", tmp_path / "audit.jsonl")
    monkeypatch.setattr(audit_log, "_tip", audit_module.GENESIS)

    settings = Settings()
    settings.permissions = PermissionConfig(policy={str(i): "prompt" for i in range(5)})
    engine = PermissionEngine(settings)

    seen: list[str | None] = []

    async def collect(event):
        seen.append(event.correlation_id)
        engine.resolve(event.payload["requestId"], False)

    unsubscribe = bus.subscribe("permission.prompt", collect)
    try:
        with pytest.raises(PermissionDenied):
            await engine.execute(
                ActionRequest(
                    capability="file.delete",
                    actor="planner",
                    summary="Delete something",
                    correlation_id="voice-turn-3",
                ),
                _noop,
            )
    finally:
        unsubscribe()

    assert seen == ["voice-turn-3"]


class TestVoiceTurnTracking:
    def test_a_turn_is_only_voice_once_registered(self):
        pipeline = voice_pipeline.VoicePipeline()

        assert pipeline.is_voice_turn("abc") is False
        assert pipeline.is_voice_turn(None) is False

        pipeline._voice_turns.add("abc")
        assert pipeline.is_voice_turn("abc") is True

        # A different turn in the same session is not swept up with it.
        assert pipeline.is_voice_turn("xyz") is False

    def test_ending_a_turn_stops_it_being_voice(self):
        pipeline = voice_pipeline.VoicePipeline()
        pipeline._voice_turns.add("abc")

        pipeline.end_voice_turn("abc")
        assert pipeline.is_voice_turn("abc") is False

        # Ending an unknown turn is harmless.
        pipeline.end_voice_turn("never-existed")
        pipeline.end_voice_turn(None)


async def _noop() -> None:
    return None
