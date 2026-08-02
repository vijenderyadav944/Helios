"""Automation Agent — rules that fire on events.

A rule is a bus topic pattern, an optional condition, and a skill to run. Because rules
execute through the skill registry, an automation cannot do anything the user could not
have asked for directly, and every firing lands in the audit log with the rule that
caused it.

Rules that would run something at level 3 or above are refused at creation. A
confirmation dialog that appears while you are asleep because a rule fired is not
consent, and an automation that silently deletes files is exactly the failure mode this
product is supposed to avoid.
"""

from __future__ import annotations

import json
import logging
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from helios.agents.base import BY_ID, Agent, AgentSpec, AgentState
from helios.bus import Event, bus
from helios.config import data_dir
from helios.permissions.levels import Level
from helios.skills import SkillError
from helios.skills import skill_registry as registry

log = logging.getLogger(__name__)

RULES_FILE = data_dir() / "automations.json"
MAX_LEVEL = int(Level.MEDIUM)
COOLDOWN = 5.0  # seconds between firings of the same rule


@dataclass
class Rule:
    id: str
    name: str
    topic: str  # bus pattern, e.g. "alert.raised" or "agent.health.*"
    skill: str
    args: dict[str, Any] = field(default_factory=dict)
    enabled: bool = True
    # Optional payload match: every key must equal the event payload's value.
    when: dict[str, Any] = field(default_factory=dict)
    created: float = field(default_factory=time.time)
    fired: int = 0
    last_fired: float = 0.0

    def matches(self, event: Event) -> bool:
        return all(event.payload.get(k) == v for k, v in self.when.items())

    def to_json(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "topic": self.topic,
            "skill": self.skill,
            "args": self.args,
            "enabled": self.enabled,
            "when": self.when,
            "created": self.created,
            "fired": self.fired,
            "lastFired": self.last_fired,
        }


@dataclass
class AutomationAgent(Agent):
    spec: AgentSpec = field(default_factory=lambda: BY_ID["automation"])
    subscriptions: tuple[str, ...] = ("*",)

    rules: dict[str, Rule] = field(default_factory=dict, init=False)

    async def on_start(self) -> None:
        self._load()
        log.info("automation agent loaded %d rules", len(self.rules))

    # ---- persistence ------------------------------------------------------

    def _load(self) -> None:
        if not RULES_FILE.exists():
            return
        try:
            raw = json.loads(RULES_FILE.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            log.exception("could not read automations.json; starting with no rules")
            return
        for item in raw:
            try:
                self.rules[item["id"]] = Rule(**item)
            except TypeError:
                log.warning("skipping malformed automation rule: %s", item)

    def _save(self) -> None:
        RULES_FILE.write_text(
            json.dumps([r.to_json() for r in self.rules.values()], indent=2),
            encoding="utf-8",
        )

    # ---- rules ------------------------------------------------------------

    def create(
        self,
        *,
        name: str,
        topic: str,
        skill: str,
        args: dict[str, Any] | None = None,
        when: dict[str, Any] | None = None,
    ) -> Rule:
        target = registry.get(skill)
        if target is None:
            raise SkillError(f"there is no skill called '{skill}'")
        if target.level > MAX_LEVEL:
            raise SkillError(
                f"'{skill}' is level {target.level} — automations are limited to level "
                f"{MAX_LEVEL} and below, because a rule that fires while you are away "
                f"cannot ask you first"
            )
        if not topic.strip():
            raise SkillError("an automation needs a trigger topic")

        rule = Rule(
            id=uuid.uuid4().hex[:10],
            name=name,
            topic=topic.strip(),
            skill=skill,
            args=dict(args or {}),
            when=dict(when or {}),
        )
        self.rules[rule.id] = rule
        self._save()
        return rule

    def delete(self, rule_id: str) -> bool:
        if self.rules.pop(rule_id, None) is None:
            return False
        self._save()
        return True

    def set_enabled(self, rule_id: str, enabled: bool) -> bool:
        rule = self.rules.get(rule_id)
        if rule is None:
            return False
        rule.enabled = enabled
        self._save()
        return True

    # ---- firing -----------------------------------------------------------

    async def handle(self, event: Event) -> None:
        # Never react to our own output, or a rule that publishes could trigger itself.
        if event.source == "automation":
            return

        now = time.time()
        for rule in list(self.rules.values()):
            if not rule.enabled or not _topic_matches(rule.topic, event.topic):
                continue
            if not rule.matches(event):
                continue
            if now - rule.last_fired < COOLDOWN:
                continue

            rule.last_fired = now
            rule.fired += 1
            self._save()

            await self.working(f"{rule.name} → {rule.skill}", event.correlation_id)
            await bus.publish(
                "automation.fired",
                {"rule": rule.id, "name": rule.name, "trigger": event.topic},
                source="automation",
                correlation_id=event.correlation_id,
            )

            try:
                await registry.run(
                    rule.skill,
                    rule.args,
                    actor="automation",
                    correlation_id=event.correlation_id,
                )
            except Exception as exc:
                log.warning("automation '%s' failed: %s", rule.name, exc)
                await bus.publish(
                    "automation.failed",
                    {"rule": rule.id, "name": rule.name, "error": str(exc)},
                    source="automation",
                )
            finally:
                await self.set_state(AgentState.IDLE)

    def snapshot(self) -> dict[str, Any]:
        base = super().snapshot()
        base["automation"] = {
            "rules": len(self.rules),
            "enabled": sum(1 for r in self.rules.values() if r.enabled),
            "fired": sum(r.fired for r in self.rules.values()),
            "maxLevel": MAX_LEVEL,
        }
        return base


def _topic_matches(pattern: str, topic: str) -> bool:
    import fnmatch

    return pattern == "*" or fnmatch.fnmatchcase(topic, pattern)
