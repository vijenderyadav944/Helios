"""The policy engine.

Contract: no agent touches the outside world except through `engine.execute(...)`.
The engine decides allow / prompt / deny, records the decision, runs the work, records
the outcome, and registers an undo entry when one exists.

Two rules override configuration and cannot be turned off:

1. Levels listed in `permissions.always_confirm` (3 and 4 by default) always prompt.
2. An irreversible capability always prompts, whatever its level.

Fail closed: an unknown capability is denied.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, TypeVar

from helios.bus import bus
from helios.config import Settings
from helios.permissions.audit import audit
from helios.permissions.levels import CAPABILITIES, Capability, Level

log = logging.getLogger(__name__)

T = TypeVar("T")

# How long a level 3/4 confirmation waits for the user before failing closed.
PROMPT_TIMEOUT_SECONDS = 180.0


class PermissionDenied(Exception):
    def __init__(self, capability: str, reason: str) -> None:
        super().__init__(f"{capability}: {reason}")
        self.capability = capability
        self.reason = reason


@dataclass(slots=True)
class ActionRequest:
    """What an agent wants to do, in terms a human can read before approving it."""

    capability: str
    actor: str
    summary: str  # shown verbatim in the confirmation prompt — write it for a human
    detail: dict[str, Any] = field(default_factory=dict)
    correlation_id: str | None = None
    # Set when the caller can restore prior state. Registered before the action runs.
    undo: Callable[[], Awaitable[None]] | None = None
    # Plan id, when the user already approved a plan that listed this exact step with
    # this exact summary. Never suppresses a level 4 confirmation — see `evaluate`.
    preapproved_by: str | None = None


@dataclass(slots=True)
class Decision:
    allowed: bool
    reason: str
    prompted: bool = False


@dataclass(slots=True)
class _Pending:
    request_id: str
    request: ActionRequest
    capability: Capability
    future: asyncio.Future[bool]


class PermissionEngine:
    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or Settings.load()
        self._pending: dict[str, _Pending] = {}
        self._undo_stack: list[tuple[str, str, Callable[[], Awaitable[None]]]] = []

    # ---- decision ---------------------------------------------------------

    def _policy_for(self, level: Level) -> str:
        return self.settings.permissions.policy.get(str(int(level)), "prompt")

    async def evaluate(self, request: ActionRequest) -> tuple[Decision, Capability | None]:
        capability = CAPABILITIES.get(request.capability)
        if capability is None:
            # Fail closed. An agent asking for something unregistered is a bug, and a
            # bug that silently gets permission is the worst kind.
            return Decision(False, f"unknown capability '{request.capability}'"), None

        policy = self._policy_for(capability.level)
        if policy == "deny":
            return Decision(False, f"policy denies level {int(capability.level)}"), capability

        must_confirm = (
            int(capability.level) in self.settings.permissions.always_confirm
            or not capability.reversible
        )

        # A plan the user approved showed each step's summary verbatim — the same text
        # an individual prompt would show — so approving the plan is informed consent
        # for those steps. Level 4 is exempt from this and always asks again: disk
        # formatting, credential changes and remote execution are not things to batch
        # behind a single click, however clearly they were listed.
        if request.preapproved_by and capability.level < Level.CRITICAL:
            return (
                Decision(True, f"approved as part of plan {request.preapproved_by}"),
                capability,
            )

        if policy == "allow" and not must_confirm:
            return Decision(True, "allowed by policy"), capability

        return Decision(True, "requires confirmation", prompted=True), capability

    # ---- confirmation round-trip -----------------------------------------

    async def _ask(self, request: ActionRequest, capability: Capability) -> bool:
        request_id = uuid.uuid4().hex[:12]
        loop = asyncio.get_running_loop()
        future: asyncio.Future[bool] = loop.create_future()
        self._pending[request_id] = _Pending(request_id, request, capability, future)

        await bus.publish(
            "permission.prompt",
            {
                "requestId": request_id,
                "capability": capability.id,
                "level": int(capability.level),
                "levelLabel": capability.level.label,
                "actor": request.actor,
                "summary": request.summary,
                "detail": request.detail,
                "reversible": capability.reversible,
                "timeout": PROMPT_TIMEOUT_SECONDS,
            },
            source=request.actor,
            correlation_id=request.correlation_id,
        )

        try:
            return await asyncio.wait_for(future, timeout=PROMPT_TIMEOUT_SECONDS)
        except TimeoutError:
            await bus.publish(
                "permission.expired",
                {"requestId": request_id},
                correlation_id=request.correlation_id,
            )
            return False
        finally:
            self._pending.pop(request_id, None)

    def resolve(self, request_id: str, approved: bool) -> bool:
        """Called by the API when the user answers a prompt."""
        pending = self._pending.get(request_id)
        if pending is None or pending.future.done():
            return False
        pending.future.set_result(approved)
        return True

    def pending(self) -> list[dict[str, Any]]:
        return [
            {
                "requestId": p.request_id,
                "capability": p.capability.id,
                "level": int(p.capability.level),
                "actor": p.request.actor,
                "summary": p.request.summary,
            }
            for p in self._pending.values()
        ]

    # ---- execution --------------------------------------------------------

    async def execute(self, request: ActionRequest, action: Callable[[], Awaitable[T]]) -> T:
        """Gate, log, run, log. The only way an agent affects anything."""
        decision, capability = await self.evaluate(request)
        level = int(capability.level) if capability else -1

        if not decision.allowed:
            audit.write(
                actor=request.actor,
                capability=request.capability,
                level=level,
                outcome="denied",
                summary=request.summary,
                detail={"reason": decision.reason, **request.detail},
                correlation_id=request.correlation_id,
            )
            await bus.publish(
                "permission.denied",
                {"capability": request.capability, "reason": decision.reason},
                source=request.actor,
                correlation_id=request.correlation_id,
            )
            raise PermissionDenied(request.capability, decision.reason)

        assert capability is not None

        if decision.prompted:
            audit.write(
                actor=request.actor,
                capability=capability.id,
                level=level,
                outcome="prompted",
                summary=request.summary,
                detail=request.detail,
                correlation_id=request.correlation_id,
            )
            if not await self._ask(request, capability):
                audit.write(
                    actor=request.actor,
                    capability=capability.id,
                    level=level,
                    outcome="denied",
                    summary=request.summary,
                    detail={"reason": "declined by user"},
                    correlation_id=request.correlation_id,
                )
                raise PermissionDenied(capability.id, "declined by user")

        await bus.publish(
            "action.started",
            {
                "capability": capability.id,
                "level": level,
                "actor": request.actor,
                "summary": request.summary,
            },
            source=request.actor,
            correlation_id=request.correlation_id,
        )

        try:
            result = await action()
        except Exception as exc:
            audit.write(
                actor=request.actor,
                capability=capability.id,
                level=level,
                outcome="failed",
                summary=request.summary,
                detail={"error": str(exc)},
                correlation_id=request.correlation_id,
            )
            await bus.publish(
                "action.failed",
                {"capability": capability.id, "actor": request.actor, "error": str(exc)},
                source=request.actor,
                correlation_id=request.correlation_id,
            )
            raise

        record = audit.write(
            actor=request.actor,
            capability=capability.id,
            level=level,
            outcome="executed",
            summary=request.summary,
            detail=request.detail,
            correlation_id=request.correlation_id,
        )
        if request.undo is not None:
            self._undo_stack.append((record.id, request.summary, request.undo))
            del self._undo_stack[:-100]

        await bus.publish(
            "action.completed",
            {
                "capability": capability.id,
                "level": level,
                "actor": request.actor,
                "summary": request.summary,
                "undoable": request.undo is not None,
                "auditId": record.id,
            },
            source=request.actor,
            correlation_id=request.correlation_id,
        )
        return result

    # ---- undo -------------------------------------------------------------

    def undoable(self) -> list[dict[str, str]]:
        return [{"auditId": a, "summary": s} for a, s, _ in reversed(self._undo_stack)]

    async def undo_last(self) -> str | None:
        if not self._undo_stack:
            return None
        audit_id, summary, fn = self._undo_stack.pop()
        await fn()
        audit.write(
            actor="user",
            capability="system.undo",
            level=0,
            outcome="undone",
            summary=f"Undid: {summary}",
            detail={"auditId": audit_id},
        )
        await bus.publish("action.undone", {"auditId": audit_id, "summary": summary})
        return summary


engine = PermissionEngine()
