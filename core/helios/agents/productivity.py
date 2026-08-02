"""Productivity Agent — reminders and the shape of your day.

Reminders are persisted, so one set at 4pm survives a restart at 4:30. Firing a
reminder is a notification, never an action: a reminder that did something while you
were away would be an automation, and those go through the Automation Agent where the
level ceiling applies.
"""

from __future__ import annotations

import json
import logging
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from typing import Any

from helios.agents.base import BY_ID, Agent, AgentSpec, AgentState
from helios.bus import bus
from helios.config import data_dir
from helios.skills import SkillError
from helios.skills import skill_registry as registry

log = logging.getLogger(__name__)

REMINDERS_FILE = data_dir() / "reminders.json"
MAX_HORIZON_DAYS = 365


@dataclass
class Reminder:
    id: str
    text: str
    due: float
    created: float = field(default_factory=time.time)
    fired: bool = False

    @property
    def overdue(self) -> bool:
        return not self.fired and self.due <= time.time()

    def to_json(self) -> dict[str, Any]:
        return {
            **asdict(self),
            "dueAt": datetime.fromtimestamp(self.due).isoformat(timespec="minutes"),
            "inSeconds": max(0, round(self.due - time.time())),
        }


@dataclass
class ProductivityAgent(Agent):
    spec: AgentSpec = field(default_factory=lambda: BY_ID["productivity"])
    interval: float = 20.0

    reminders: dict[str, Reminder] = field(default_factory=dict, init=False)

    async def on_start(self) -> None:
        self._load()
        pending = sum(1 for r in self.reminders.values() if not r.fired)
        log.info("productivity agent loaded %d pending reminders", pending)

    # ---- persistence ------------------------------------------------------

    def _load(self) -> None:
        if not REMINDERS_FILE.exists():
            return
        try:
            raw = json.loads(REMINDERS_FILE.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            log.exception("could not read reminders.json")
            return
        for item in raw:
            try:
                self.reminders[item["id"]] = Reminder(
                    id=item["id"],
                    text=item["text"],
                    due=item["due"],
                    created=item.get("created", time.time()),
                    fired=item.get("fired", False),
                )
            except (KeyError, TypeError):
                log.warning("skipping malformed reminder: %s", item)

    def _save(self) -> None:
        # Keep fired reminders for a day so "what did you remind me about?" works.
        cutoff = time.time() - 86_400
        keep = [
            r for r in self.reminders.values() if not r.fired or r.due > cutoff
        ]
        self.reminders = {r.id: r for r in keep}
        REMINDERS_FILE.write_text(
            json.dumps([asdict(r) for r in keep], indent=2), encoding="utf-8"
        )

    # ---- reminders --------------------------------------------------------

    def add(self, text: str, *, in_minutes: float | None = None, at: str | None = None) -> Reminder:
        if not text.strip():
            raise SkillError("a reminder needs something to say")

        if in_minutes is not None:
            if in_minutes <= 0:
                raise SkillError("a reminder has to be in the future")
            due = time.time() + in_minutes * 60
        elif at:
            due = _parse_when(at)
        else:
            raise SkillError("say when — either in_minutes or a time like '17:30'")

        if due > time.time() + MAX_HORIZON_DAYS * 86_400:
            raise SkillError("that is more than a year away; use a calendar for that")

        reminder = Reminder(id=uuid.uuid4().hex[:10], text=text.strip(), due=due)
        self.reminders[reminder.id] = reminder
        self._save()
        return reminder

    def cancel(self, reminder_id: str) -> bool:
        if self.reminders.pop(reminder_id, None) is None:
            return False
        self._save()
        return True

    def pending(self) -> list[Reminder]:
        return sorted(
            (r for r in self.reminders.values() if not r.fired), key=lambda r: r.due
        )

    async def tick(self) -> None:
        due = [r for r in self.reminders.values() if r.overdue]
        if not due:
            return

        for reminder in due:
            reminder.fired = True
            await self.working(f"Reminder: {reminder.text[:50]}")
            await bus.publish(
                "reminder.due",
                {"id": reminder.id, "text": reminder.text},
                source="productivity",
            )
            try:
                await registry.run(
                    "notify",
                    {"title": "Helios reminder", "message": reminder.text},
                    actor="productivity",
                )
            except Exception as exc:
                log.info("could not show the reminder notification: %s", exc)

        self._save()
        await self.set_state(AgentState.IDLE)

    def snapshot(self) -> dict[str, Any]:
        base = super().snapshot()
        pending = self.pending()
        base["productivity"] = {
            "pending": len(pending),
            "next": pending[0].to_json() if pending else None,
        }
        return base


def _parse_when(raw: str) -> float:
    """Accept '17:30' or '2026-08-03 09:00'. Bare times mean the next occurrence."""
    text = raw.strip()
    now = datetime.now()

    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt).timestamp()
        except ValueError:
            continue

    for fmt in ("%H:%M", "%H%M", "%I:%M%p", "%I%p"):
        try:
            parsed = datetime.strptime(text.upper().replace(" ", ""), fmt)
        except ValueError:
            continue
        candidate = now.replace(
            hour=parsed.hour, minute=parsed.minute, second=0, microsecond=0
        )
        if candidate <= now:
            candidate += timedelta(days=1)  # "at 9am" said at 10am means tomorrow
        return candidate.timestamp()

    raise SkillError(f"could not read '{raw}' as a time — try '17:30' or '2026-08-03 09:00'")
