"""Security Agent — posture monitoring.

Scoped honestly: this watches what your defences are set to and what is exposed, and
raises an alert when that changes for the worse. It is not an EDR, does not do
behavioural malware detection, and never quarantines or deletes anything. Findings
surface as sunspots on the star and as cards you can act on.

Checks run on a slow cycle because none of this changes minute to minute, and a
security agent that pegs a core is its own kind of problem.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from typing import Any

from helios.agents.base import BY_ID, Agent, AgentSpec, AgentState
from helios.agents.health import Alert
from helios.bus import bus
from helios.skills import SkillError
from helios.skills import skill_registry as registry

log = logging.getLogger(__name__)

CHECK_INTERVAL = 900.0  # 15 minutes
FIRST_CHECK_DELAY = 12.0  # let the machine settle after launch


@dataclass
class SecurityAgent(Agent):
    spec: AgentSpec = field(default_factory=lambda: BY_ID["security"])
    interval: float = CHECK_INTERVAL

    _alerts: dict[str, Alert] = field(default_factory=dict, init=False)
    _last: dict[str, Any] = field(default_factory=dict, init=False)
    _first_run: bool = field(default=True, init=False)

    @property
    def alerts(self) -> list[dict[str, Any]]:
        return [a.to_json() for a in self._alerts.values()]

    @property
    def posture(self) -> dict[str, Any]:
        return self._last

    async def tick(self) -> None:
        if self._first_run:
            self._first_run = False
            await asyncio.sleep(FIRST_CHECK_DELAY)

        await self.working("Check security posture")
        found: dict[str, Alert] = {}
        report: dict[str, Any] = {}

        report["posture"] = await self._safely("security_posture")
        for concern in (report["posture"] or {}).get("concerns", []):
            key = f"security-{_slug(concern)}"
            found[key] = Alert(key, "critical", "Security protection is off", concern, agent="security")

        report["ports"] = await self._safely("listening_ports")
        for exposed in (report["ports"] or {}).get("notableExposed", []):
            key = f"exposed-{_slug(exposed)}"
            found[key] = Alert(
                key,
                "warn",
                "Service reachable from the network",
                f"{exposed} is listening beyond loopback.",
                agent="security",
            )

        report["startup"] = await self._safely("startup_items")

        self._last = report
        self._diff(found)
        await self.set_state(AgentState.IDLE)
        await bus.publish(
            "agent.security.report",
            {"alerts": self.alerts, "checks": list(report)},
            source="security",
        )

    async def _safely(self, skill: str) -> dict[str, Any] | None:
        """A check that cannot run must not take the agent down with it."""
        try:
            return await registry.run(skill, {}, actor="security")
        except SkillError as exc:
            log.info("security check '%s' unavailable: %s", skill, exc)
        except Exception:
            log.exception("security check '%s' failed", skill)
        return None

    def _diff(self, found: dict[str, Alert]) -> None:
        for key, alert in found.items():
            if key not in self._alerts:
                asyncio.create_task(
                    bus.publish("alert.raised", alert.to_json(), source="security")
                )
        for key in self._alerts:
            if key not in found:
                asyncio.create_task(
                    bus.publish("alert.cleared", {"id": key}, source="security")
                )
        self._alerts = found

    def snapshot(self) -> dict[str, Any]:
        base = super().snapshot()
        base["security"] = {
            "alerts": len(self._alerts),
            "checked": bool(self._last),
            "scope": "posture and exposure — not malware detection",
        }
        return base


def _slug(text: str) -> str:
    return "".join(c if c.isalnum() else "-" for c in text.lower())[:40].strip("-")
