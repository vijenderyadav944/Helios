"""Which agent owns which skill.

Not cosmetic: the HUD's agent view is the only place that answers "how do I use the
others", and an agent that appears to own nothing looks like a light that does nothing.
"""

from __future__ import annotations

import pytest

from helios.agents import ROSTER
from helios.skills import skill_registry as registry
from helios.skills.registry import owner_of


def test_every_skill_belongs_to_a_real_agent():
    known = {a.id for a in ROSTER}
    for skill in registry.all():
        assert skill.agent in known, f"{skill.name} claims unknown agent {skill.agent!r}"


@pytest.mark.parametrize(
    ("skill_name", "expected"),
    [
        ("read_file", "file"),
        ("search_files", "file"),
        ("read_telemetry", "health"),
        ("list_processes", "health"),
        ("security_posture", "security"),
        ("listening_ports", "security"),
        ("git_status", "coding"),
        ("run_command", "coding"),
        ("find_elements", "vision"),
        ("click_element", "vision"),
        ("describe_screen", "vision"),
        ("open_url", "browser"),
        ("web_search", "browser"),
        ("recall", "memory"),
        ("remember", "memory"),
        ("notify", "comms"),
        ("set_reminder", "productivity"),
        ("create_automation", "automation"),
        ("launch_app", "device"),
        ("open_in_app", "device"),
        ("control_media", "device"),
        ("ask_user", "orchestrator"),
    ],
)
def test_skills_land_with_the_agent_a_person_would_expect(skill_name, expected):
    skill = registry.get(skill_name)
    assert skill is not None, f"{skill_name} is not registered"
    assert skill.agent == expected


def test_capability_prefix_uses_the_longest_match():
    """`device.notify` is Communication; the rest of `device.*` is Device."""
    assert owner_of("notify", "device.notify") == "comms"
    assert owner_of("something", "device.read") == "device"


def test_reminders_are_productivity_despite_the_automation_capability():
    """They are created through automation.create but nobody thinks of them that way."""
    assert owner_of("set_reminder", "automation.create") == "productivity"
    assert owner_of("create_automation", "automation.create") == "automation"


def test_agents_that_own_skills_are_reachable_by_asking():
    """An agent with skills but no examples cannot be discovered by a user."""
    owned = {skill.agent for skill in registry.all()}
    for spec in ROSTER:
        if spec.id in owned:
            assert spec.examples, f"{spec.id} owns skills but suggests nothing to say"


def test_every_agent_offers_something_to_try():
    for spec in ROSTER:
        assert spec.examples, f"{spec.id} has no examples, so it looks inert"
