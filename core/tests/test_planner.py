"""The planner's job is to be untrusted safely.

A model can propose anything; the point of validation is that only steps the registry
already knows how to gate can survive into a plan. These tests cover the ways a model
gets it wrong — invented skills, missing arguments, runaway plans — plus the rule that
level 4 is never batched behind a plan approval.
"""

from __future__ import annotations

import pytest

from helios.agents.planner import MAX_STEPS, PlannerAgent, PlanRejected, _parse_json
from helios.skills import skill_registry as registry


@pytest.fixture
def planner():
    return PlannerAgent()


def _payload(steps):
    return {"intent": "plan", "rationale": "because", "steps": steps}


def test_valid_plan_is_accepted(planner):
    plan = planner._validate(
        "read my notes",
        _payload([{"skill": "read_file", "args": {"path": "C:/notes.txt"}, "why": "read it"}]),
    )

    assert len(plan.steps) == 1
    assert plan.steps[0].skill == "read_file"
    # The summary is what a confirmation would show, so it must name the actual target.
    assert "C:/notes.txt" in plan.steps[0].summary


def test_invented_skill_rejects_the_whole_plan(planner):
    """Dropping the bad step would run a plan that no longer matches its own preview."""
    with pytest.raises(PlanRejected, match="unknown skill 'exfiltrate_everything'"):
        planner._validate(
            "do something",
            _payload(
                [
                    {"skill": "read_file", "args": {"path": "C:/a.txt"}, "why": "ok"},
                    {"skill": "exfiltrate_everything", "args": {}, "why": "nope"},
                ]
            ),
        )


def test_missing_required_argument_is_rejected(planner):
    with pytest.raises(PlanRejected, match="missing path"):
        planner._validate("read", _payload([{"skill": "read_file", "args": {}, "why": "x"}]))


def test_runaway_plan_is_rejected(planner):
    steps = [
        {"skill": "read_file", "args": {"path": f"C:/{i}.txt"}, "why": "x"}
        for i in range(MAX_STEPS + 1)
    ]
    with pytest.raises(PlanRejected, match="refusing anything over"):
        planner._validate("lots", _payload(steps))


def test_malformed_steps_are_rejected(planner):
    with pytest.raises(PlanRejected):
        planner._validate("x", _payload(["not an object"]))
    with pytest.raises(PlanRejected):
        planner._validate("x", {"intent": "plan", "steps": {"not": "a list"}})


def test_plan_risk_is_the_highest_step(planner):
    plan = planner._validate(
        "tidy up",
        _payload(
            [
                {"skill": "search_files", "args": {"directory": "C:/x", "pattern": "*"}, "why": "find"},
                {"skill": "delete_file", "args": {"path": "C:/x/old.txt"}, "why": "remove"},
            ]
        ),
    )

    assert plan.risk == 3
    assert plan.needs_approval


def test_read_only_plans_do_not_nag(planner):
    plan = planner._validate(
        "what is running",
        _payload([{"skill": "list_processes", "args": {}, "why": "check"}]),
    )

    assert plan.risk == 0
    assert not plan.needs_approval


def test_every_registered_skill_maps_to_a_gated_capability():
    from helios.permissions.levels import CAPABILITIES

    for s in registry.all():
        assert s.capability in CAPABILITIES, f"{s.name} is ungated"
        assert s.summarise({}) , f"{s.name} produces an empty confirmation summary"


class TestJsonParsing:
    def test_plain_object(self):
        assert _parse_json('{"intent": "conversation"}')["intent"] == "conversation"

    def test_fenced_block(self):
        raw = 'Here you go:\n```json\n{"intent": "plan", "steps": []}\n```\nHope that helps.'
        assert _parse_json(raw)["intent"] == "plan"

    def test_object_buried_in_prose(self):
        assert _parse_json('Sure! {"intent": "plan"} done')["intent"] == "plan"

    @pytest.mark.parametrize("raw", ["", "   ", "no json at all", "[1, 2, 3]"])
    def test_unusable_output_raises(self, raw):
        with pytest.raises(ValueError):
            _parse_json(raw)
