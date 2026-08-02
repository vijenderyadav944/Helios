"""Reminder and automation skills.

These delegate to the agents that own the state rather than touching the files, so a
reminder set by a model is persisted, audited and cancellable exactly like one set by
hand.
"""

from __future__ import annotations

from typing import Any

from helios.skills.registry import SkillError, skill


def _agent(agent_id: str, kind: type) -> Any:
    from helios.orchestrator import orchestrator

    agent = orchestrator.agents.get(agent_id)
    if not isinstance(agent, kind):
        raise SkillError(f"the {agent_id} agent is not running")
    return agent


def _productivity() -> Any:
    from helios.agents.productivity import ProductivityAgent

    return _agent("productivity", ProductivityAgent)


def _automation() -> Any:
    from helios.agents.automation import AutomationAgent

    return _agent("automation", AutomationAgent)


@skill(
    name="set_reminder",
    capability="automation.create",
    description=(
        "Remind the user about something later. Give either in_minutes or a time like "
        "'17:30'. Fires a desktop notification; it never takes an action on its own."
    ),
    parameters={
        "text": {"type": "string", "description": "What to remind them about"},
        "in_minutes": {"type": "number", "description": "Minutes from now"},
        "at": {"type": "string", "description": "A time like '17:30' or '2026-08-03 09:00'"},
    },
    required=("text",),
    summarise=lambda a: (
        f"Remind you in {a['in_minutes']} minutes: {a.get('text')}"
        if a.get("in_minutes")
        else f"Remind you at {a.get('at')}: {a.get('text')}"
    ),
)
async def set_reminder(
    text: str, in_minutes: float | None = None, at: str | None = None
) -> dict[str, Any]:
    reminder = _productivity().add(text, in_minutes=in_minutes, at=at)
    return reminder.to_json()


@skill(
    name="list_reminders",
    capability="memory.read",
    description="List reminders that have not fired yet.",
    parameters={},
    summarise=lambda _: "List pending reminders",
)
async def list_reminders() -> dict[str, Any]:
    pending = _productivity().pending()
    return {"count": len(pending), "reminders": [r.to_json() for r in pending]}


@skill(
    name="cancel_reminder",
    capability="automation.create",
    description="Cancel a pending reminder by its id.",
    parameters={"reminder_id": {"type": "string", "description": "The reminder's id"}},
    required=("reminder_id",),
    summarise=lambda a: f"Cancel reminder {a.get('reminder_id')}",
)
async def cancel_reminder(reminder_id: str) -> dict[str, Any]:
    if not _productivity().cancel(reminder_id):
        raise SkillError(f"there is no pending reminder with id '{reminder_id}'")
    return {"cancelled": reminder_id}


@skill(
    name="create_automation",
    capability="automation.create",
    description=(
        "Create a rule that runs a skill whenever an event happens. Triggers are bus "
        "topics such as 'file.downloaded', 'alert.raised' or 'agent.health.reading'. "
        "Rules are limited to level 2 skills and below."
    ),
    parameters={
        "name": {"type": "string", "description": "What the rule is for"},
        "topic": {"type": "string", "description": "Event topic to trigger on"},
        "skill": {"type": "string", "description": "Skill to run when it fires"},
        "args": {"type": "object", "description": "Arguments for that skill"},
        "when": {
            "type": "object",
            "description": "Optional payload fields that must match, e.g. {\"severity\": \"critical\"}",
        },
    },
    required=("name", "topic", "skill"),
    summarise=lambda a: f"Create automation '{a.get('name')}': on {a.get('topic')} run {a.get('skill')}",
)
async def create_automation(
    name: str,
    topic: str,
    skill: str,
    args: dict[str, Any] | None = None,
    when: dict[str, Any] | None = None,
) -> dict[str, Any]:
    rule = _automation().create(
        name=name, topic=topic, skill=skill, args=args, when=when
    )
    return rule.to_json()


@skill(
    name="list_automations",
    capability="memory.read",
    description="List the automation rules that are set up.",
    parameters={},
    summarise=lambda _: "List automation rules",
)
async def list_automations() -> dict[str, Any]:
    rules = _automation().rules
    return {"count": len(rules), "automations": [r.to_json() for r in rules.values()]}


@skill(
    name="delete_automation",
    capability="automation.create",
    description="Delete an automation rule by its id.",
    parameters={"rule_id": {"type": "string", "description": "The rule's id"}},
    required=("rule_id",),
    summarise=lambda a: f"Delete automation {a.get('rule_id')}",
)
async def delete_automation(rule_id: str) -> dict[str, Any]:
    if not _automation().delete(rule_id):
        raise SkillError(f"there is no automation with id '{rule_id}'")
    return {"deleted": rule_id}
