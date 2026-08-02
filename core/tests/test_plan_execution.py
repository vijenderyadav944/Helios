"""End-to-end plan execution, without an LLM in the loop.

Plans are built here the way a model would have produced them, so this exercises the
part that actually touches the machine: ordering, the permission path, stopping on
failure, and the audit trail.
"""

from __future__ import annotations

import pytest

from helios.agents.planner import PlannerAgent, StepStatus
from helios.bus import bus
from helios.config import PermissionConfig, Settings
from helios.permissions import PermissionEngine
from helios.skills import files as file_skills
from helios.skills import registry as registry_module


@pytest.fixture(autouse=True)
def permissive(monkeypatch, tmp_path):
    from helios.permissions import audit as audit_module
    from helios.permissions import audit_log

    monkeypatch.setattr(audit_log, "path", tmp_path / "audit.jsonl")
    monkeypatch.setattr(audit_log, "_tip", audit_module.GENESIS)

    settings = Settings()
    settings.permissions = PermissionConfig(
        policy={str(i): "allow" for i in range(5)}, always_confirm=[]
    )
    monkeypatch.setattr(registry_module, "engine", PermissionEngine(settings))
    monkeypatch.setattr(file_skills, "TRASH", tmp_path / "trash")
    yield


@pytest.fixture
def planner():
    return PlannerAgent()


def _plan(planner, steps, goal="do the thing"):
    return planner._validate(goal, {"intent": "plan", "rationale": "", "steps": steps})


async def test_steps_run_in_order(planner, tmp_path):
    first = tmp_path / "one.txt"
    second = tmp_path / "two.txt"

    plan = _plan(
        planner,
        [
            {"skill": "write_file", "args": {"path": str(first), "content": "1"}, "why": "a"},
            {"skill": "write_file", "args": {"path": str(second), "content": "2"}, "why": "b"},
        ],
    )
    plan.approved = True
    await planner.execute(plan)

    assert plan.status == "completed"
    assert [s.status for s in plan.steps] == [StepStatus.DONE, StepStatus.DONE]
    assert first.read_text(encoding="utf-8") == "1"
    assert second.read_text(encoding="utf-8") == "2"


async def test_failure_stops_the_plan(planner, tmp_path):
    """Later steps assumed the earlier one worked; running them anyway makes a mess."""
    survivor = tmp_path / "should-not-exist.txt"

    plan = _plan(
        planner,
        [
            {"skill": "read_file", "args": {"path": str(tmp_path / "ghost.txt")}, "why": "a"},
            {"skill": "write_file", "args": {"path": str(survivor), "content": "x"}, "why": "b"},
        ],
    )
    plan.approved = True
    await planner.execute(plan)

    assert plan.status == "failed"
    assert plan.steps[0].status is StepStatus.FAILED
    assert "does not exist" in (plan.steps[0].error or "")
    assert plan.steps[1].status is StepStatus.SKIPPED
    assert not survivor.exists()


async def test_declined_plan_changes_nothing(planner, tmp_path):
    target = tmp_path / "untouched.txt"

    plan = _plan(
        planner,
        [{"skill": "write_file", "args": {"path": str(target), "content": "x"}, "why": "a"}],
    )
    plan.approved = False
    await planner.execute(plan)

    assert plan.status == "declined"
    assert not target.exists()
    assert planner.summarise(plan) == "Plan declined. Nothing was changed."


async def test_every_step_lands_in_the_audit_log(planner, tmp_path):
    from helios.permissions import audit_log

    plan = _plan(
        planner,
        [
            {"skill": "list_processes", "args": {"limit": 3}, "why": "look"},
            {"skill": "write_file", "args": {"path": str(tmp_path / "a.txt"), "content": "x"}, "why": "write"},
        ],
    )
    plan.approved = True
    await planner.execute(plan)

    executed = [r for r in audit_log.read() if r["outcome"] == "executed"]
    capabilities = {r["capability"] for r in executed}
    assert {"system.processes.read", "file.write"} <= capabilities
    assert all(r["actor"] == "planner" for r in executed)
    assert audit_log.verify() == (True, None)


async def test_plan_lifecycle_is_published(planner, tmp_path):
    seen: list[str] = []

    async def collect(event):
        seen.append(event.topic)

    unsubscribe = bus.subscribe("plan.*", collect)
    try:
        plan = _plan(
            planner,
            [{"skill": "write_file", "args": {"path": str(tmp_path / "b.txt"), "content": "x"}, "why": "a"}],
        )
        plan.approved = True
        await planner.execute(plan)
    finally:
        unsubscribe()

    assert "plan.started" in seen
    assert "plan.step" in seen
    assert "plan.finished" in seen


async def test_summary_reports_what_happened(planner, tmp_path):
    plan = _plan(
        planner,
        [
            {"skill": "write_file", "args": {"path": str(tmp_path / "c.txt"), "content": "x"}, "why": "a"},
            {"skill": "read_file", "args": {"path": str(tmp_path / "missing.txt")}, "why": "b"},
        ],
    )
    plan.approved = True
    await planner.execute(plan)

    summary = planner.summarise(plan)
    assert "c.txt" in summary
    assert "Failed:" in summary
    # It must not claim the failed step succeeded.
    assert "missing.txt" in summary
