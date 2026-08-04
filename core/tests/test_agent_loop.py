"""The agent loop.

The complaint: "it only does one step and stops, then we need to tell it again". That
was single-shot planning — one model call produced one batch of tool calls, they ran,
and the turn ended. Anything needing "look, then decide" stopped after the looking.

These tests drive the loop with a scripted model so the branching is deterministic.
"""

from __future__ import annotations

import pytest

from helios.agents.planner import MAX_ROUNDS, PlannerAgent, StepStatus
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


class _ScriptedPlanner(PlannerAgent):
    """Replays a fixed sequence of model responses, recording what it was shown."""

    def __init__(self, script):
        super().__init__()
        self.script = list(script)
        self.contexts: list[str] = []
        self.reports: list[str] = []
        self.approvals = 0

    async def _ask(self, goal, history, context, correlation_id):
        self.contexts.append(context)
        return self.script.pop(0) if self.script else {"intent": "conversation", "reply": "done"}

    async def request_approval(self, plan, timeout=180.0, correlation_id=None):
        # Stands in for the user clicking Allow, and counts how often they were asked.
        self.approvals += 1
        plan.approved = True
        return True

    async def report(self, plan, *, correlation_id=None):
        summary = self.summarise(plan)
        self.reports.append(summary)
        return summary


def _step(path, content="x"):
    return {"skill": "write_file", "args": {"path": str(path), "content": content}, "why": ""}


async def test_it_keeps_going_across_rounds(tmp_path):
    """Three rounds of one step each — previously only the first would have run."""
    first, second, third = (tmp_path / f"{n}.txt" for n in ("one", "two", "three"))
    planner = _ScriptedPlanner(
        [
            {"intent": "plan", "steps": [_step(first)]},
            {"intent": "plan", "steps": [_step(second)]},
            {"intent": "plan", "steps": [_step(third)]},
            {"intent": "conversation", "reply": "All three written."},
        ]
    )

    await planner.pursue("write three files")

    assert first.exists() and second.exists() and third.exists()


async def test_each_round_sees_what_the_last_one_returned(tmp_path):
    """This is what stops it losing context between steps."""
    planner = _ScriptedPlanner(
        [
            {"intent": "plan", "steps": [_step(tmp_path / "a.txt", "hello")]},
            {"intent": "conversation", "reply": "done"},
        ]
    )

    await planner.pursue("write a file")

    assert len(planner.contexts) >= 2
    second_round = planner.contexts[1]
    assert "Steps already carried out" in second_round
    assert "a.txt" in second_round
    assert "do not repeat them" in second_round


async def test_an_identical_call_is_never_run_twice(tmp_path):
    """Observed against a real model: six identical directory listings in one task.

    The prompt asks it not to repeat steps; that is guidance, not a guarantee. A model
    that cannot work out its next move proposes the call it just made until the round
    budget runs out, and the user gets the step summary back instead of an answer.
    """
    target = tmp_path / "same.txt"
    planner = _ScriptedPlanner(
        [{"intent": "plan", "steps": [_step(target, "first")]}] * MAX_ROUNDS
    )

    await planner.pursue("do the same thing over and over")

    plan = next(iter(planner.plans.values()))
    ran = [s for s in plan.steps if s.status is StepStatus.DONE]
    assert len(ran) == 1, f"the same call ran {len(ran)} times"
    # It stops as soon as a round adds nothing, rather than burning every round.
    assert len(planner.contexts) < MAX_ROUNDS
    assert target.read_text() == "first", "the first result must not be overwritten"


async def test_one_barren_round_gets_a_nudge_rather_than_the_exit(tmp_path):
    """Stopping on the first all-repeat round abandoned the rest of the goal.

    Asked to "open YouTube and play a song", the model re-proposed the open. Treating
    that as the end meant it never reached the playing, and the user was told "I did
    not actually play any song" — the one-step-and-stops complaint, reintroduced by the
    repeat guard itself.
    """
    a, b = tmp_path / "a.txt", tmp_path / "b.txt"
    planner = _ScriptedPlanner(
        [
            {"intent": "plan", "steps": [_step(a, "one")]},
            {"intent": "plan", "steps": [_step(a, "one")]},   # barren
            {"intent": "plan", "steps": [_step(b, "two")]},   # the real next step
            {"intent": "conversation", "reply": "done"},
        ]
    )

    await planner.pursue("open the thing, then use it")

    assert b.exists(), "the loop gave up before doing the outstanding work"
    nudge = [c for c in planner.contexts if "already been done" in c]
    assert nudge, "the model should be told plainly that nothing new ran"


async def test_two_barren_rounds_running_do_stop_it(tmp_path):
    planner = _ScriptedPlanner(
        [{"intent": "plan", "steps": [_step(tmp_path / "a.txt", "one")]}] * MAX_ROUNDS
    )

    await planner.pursue("go round in circles")

    plan = next(iter(planner.plans.values()))
    assert len([s for s in plan.steps if s.status is StepStatus.DONE]) == 1
    assert len(planner.contexts) <= 3, "should stop after the second barren round"


async def test_a_repeat_does_not_block_genuinely_new_work(tmp_path):
    """Only the duplicate is dropped; a fresh step in the same round still runs."""
    a, b = tmp_path / "a.txt", tmp_path / "b.txt"
    planner = _ScriptedPlanner(
        [
            {"intent": "plan", "steps": [_step(a, "one")]},
            # Round two proposes the same call again, plus something new.
            {"intent": "plan", "steps": [_step(a, "one"), _step(b, "two")]},
            {"intent": "conversation", "reply": "done"},
        ]
    )

    await planner.pursue("write two files, clumsily")

    assert a.read_text() == "one"
    assert b.read_text() == "two", "the new step must still run"


async def test_the_same_skill_with_different_arguments_is_not_a_repeat(tmp_path):
    """Identity is skill *and* arguments — listing two folders is two real steps."""
    a, b = tmp_path / "a.txt", tmp_path / "b.txt"
    planner = _ScriptedPlanner(
        [
            {"intent": "plan", "steps": [_step(a, "one")]},
            {"intent": "plan", "steps": [_step(b, "two")]},
            {"intent": "conversation", "reply": "done"},
        ]
    )

    await planner.pursue("write two files")

    assert a.exists() and b.exists()


async def test_no_tool_calls_ends_the_loop(tmp_path):
    planner = _ScriptedPlanner([{"intent": "conversation", "reply": "Nothing to do."}])

    reply = await planner.pursue("what is two plus two")

    assert reply == "Nothing to do."
    assert planner.reports == [], "a pure answer should not be reported as a plan"


async def test_a_failed_step_stops_the_loop(tmp_path):
    """Later rounds would be planned on top of something that did not happen."""
    later = tmp_path / "should-not-exist.txt"
    planner = _ScriptedPlanner(
        [
            {
                "intent": "plan",
                "steps": [{"skill": "read_file", "args": {"path": str(tmp_path / "ghost.txt")}, "why": ""}],
            },
            {"intent": "plan", "steps": [_step(later)]},
        ]
    )

    await planner.pursue("read then write")

    assert not later.exists()
    plan = next(iter(planner.plans.values()))
    assert plan.status == "failed"
    assert plan.steps[0].status is StepStatus.FAILED


async def test_rounds_are_bounded(tmp_path):
    """A model that keeps calling tools must not run all afternoon."""
    planner = _ScriptedPlanner(
        [{"intent": "plan", "steps": [_step(tmp_path / f"{i}.txt")]} for i in range(50)]
    )

    await planner.pursue("keep going forever")

    plan = next(iter(planner.plans.values()))
    assert len(plan.steps) <= MAX_ROUNDS


async def test_approval_is_asked_once_for_the_whole_task(tmp_path):
    """Four rounds must not mean four prompts — that teaches people to click blindly."""
    planner = _ScriptedPlanner(
        [
            {"intent": "plan", "steps": [_step(tmp_path / "a.txt")]},
            {"intent": "plan", "steps": [_step(tmp_path / "b.txt")]},
            {"intent": "plan", "steps": [_step(tmp_path / "c.txt")]},
            {"intent": "conversation", "reply": "done"},
        ]
    )

    await planner.pursue("write three files")

    assert planner.approvals == 1, f"asked {planner.approvals} times"


async def test_raising_the_risk_asks_again(tmp_path):
    """Approving level 2 is not approval for a level 3 step that appears later."""
    target = tmp_path / "gone.txt"
    target.write_text("bye", encoding="utf-8")

    planner = _ScriptedPlanner(
        [
            {"intent": "plan", "steps": [_step(tmp_path / "a.txt")]},  # level 2
            {
                "intent": "plan",
                "steps": [{"skill": "delete_file", "args": {"path": str(target)}, "why": ""}],
            },  # level 3
            {"intent": "conversation", "reply": "done"},
        ]
    )

    await planner.pursue("write then delete")

    assert planner.approvals == 2


async def test_steps_accumulate_into_one_plan(tmp_path):
    """The HUD should show one task, not a flicker of separate ones."""
    planner = _ScriptedPlanner(
        [
            {"intent": "plan", "steps": [_step(tmp_path / "a.txt")]},
            {"intent": "plan", "steps": [_step(tmp_path / "b.txt")]},
            {"intent": "conversation", "reply": "done"},
        ]
    )

    await planner.pursue("two files")

    assert len(planner.plans) == 1
    plan = next(iter(planner.plans.values()))
    assert [s.id for s in plan.steps] == ["s1", "s2"], "step ids should stay sequential"
    assert plan.status == "completed"
