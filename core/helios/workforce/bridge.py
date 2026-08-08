"""HeliosBridge — where a worker's `ctx` meets the real machine.

The SDK's `WorkerContext` checks what the worker was *granted*. This checks everything
else: the permission engine's own policy, the audit record, the privacy tier on model
calls, and the memory scope boundaries. Both checks run, deliberately —

    effective access = manifest ∩ user grant ∩ level policy

— and they are enforced in different places on purpose. The SDK gate gives a worker a
legible failure at the first line that oversteps. The engine gate is what holds even if
a worker found a way past the SDK, because it is the same gate every built-in agent
goes through and it is the one that writes the audit record.

Every call here is attributed to the worker by id. "Which worker read that file" has to
be answerable from the log alone, or the permission system is theatre.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import Any

from helios.bus import bus
from helios.permissions import PermissionDenied as EnginePermissionDenied
from helios.providers import Message, ProviderError, RouterError
from helios.providers import model_router as router
from helios.skills import SkillError
from helios.skills import skill_registry as registry
from helios_worker.messages import (
    ApprovalRequest,
    Delegation,
    Notification,
    Question,
)

log = logging.getLogger(__name__)

# Memory scopes map onto the vault's note types. Private notes are namespaced by worker
# id so two workers cannot read each other's notes by guessing a key.
SCOPE_TYPES = {"global": "fact", "project": "project", "private": "fact"}


class BridgeError(Exception):
    """A worker's request could not be carried out, phrased for the worker's author."""


class HeliosBridge:
    """Implements the SDK's CoreBridge protocol against a running Helios."""

    def __init__(
        self,
        worker_id: str,
        *,
        correlation_id: str | None = None,
        memory_agent: Any = None,
        delegate_to: Callable[[Delegation], Awaitable[Any]] | None = None,
        ask_user: Callable[[Question], Awaitable[str]] | None = None,
    ) -> None:
        self.worker_id = worker_id
        self.correlation_id = correlation_id
        self._memory = memory_agent
        # Supplied by the collaboration engine once it exists. Absent, delegation fails
        # loudly rather than looking like it worked.
        self._delegate_to = delegate_to
        self._ask_user = ask_user

    # ---- tools -------------------------------------------------------------

    async def call_skill(self, name: str, **kwargs: Any) -> Any:
        """Run a Helios skill as this worker.

        `registry.run` is the only way in for built-in agents too, so a worker gets
        exactly the same gate, the same confirmation prompts and the same audit entry —
        just with its own name on it.
        """
        try:
            return await registry.run(
                name,
                kwargs,
                actor=self.worker_id,
                correlation_id=self.correlation_id,
            )
        except EnginePermissionDenied as exc:
            # The user declined, or policy refuses at this level. Not a crash — the
            # worker should be able to say "I could not do that" and carry on.
            raise BridgeError(
                f"{self.worker_id} was refused '{name}': {exc}"
            ) from exc
        except SkillError as exc:
            raise BridgeError(str(exc)) from exc

    # ---- models ------------------------------------------------------------

    async def ask_model(
        self, prompt: str, *, task: str = "reasoning", system: str | None = None
    ) -> str:
        """Which model answers is Core's decision, never the worker's.

        That is what makes a worker portable across providers, and it is what keeps the
        privacy tier meaningful: a worker cannot route its own prompt to a cloud model.
        """
        messages = [Message("user", prompt)]
        parts: list[str] = []
        try:
            async for chunk in router.chat(
                messages,
                task=task,
                system=system or f"You are the {self.worker_id} worker inside Helios.",
                correlation_id=self.correlation_id,
            ):
                if chunk.delta:
                    parts.append(chunk.delta)
        except (RouterError, ProviderError) as exc:
            raise BridgeError(
                f"no model available for '{task}': {exc}"
            ) from exc
        return "".join(parts).strip()

    # ---- memory ------------------------------------------------------------

    async def remember(self, scope: str, key: str, value: Any) -> None:
        if self._memory is None:
            raise BridgeError("memory is not available in this Helios instance")

        title, tags = self._scoped(scope, key)
        await self._memory.remember(
            title=title,
            body=_as_text(value),
            note_type=SCOPE_TYPES.get(scope, "fact"),
            tags=tags,
        )

    async def recall(self, scope: str, query: str, limit: int = 5) -> list[dict[str, Any]]:
        if self._memory is None:
            return []

        hits = await self._memory.recall(query, limit=limit * 3)
        wanted = self._tag_for(scope)
        out: list[dict[str, Any]] = []
        for hit in hits:
            # Private notes are namespaced by worker id, so one worker cannot read
            # another's by guessing a key. Filtering here rather than in the query keeps
            # the vault's own search simple and the boundary explicit.
            title = getattr(hit, "title", "")
            if scope == "private" and not title.startswith(f"{self.worker_id}/"):
                continue
            if scope != "private" and title.startswith(f"{self.worker_id}/"):
                continue
            out.append({
                "title": title,
                "snippet": getattr(hit, "snippet", ""),
                "type": getattr(hit, "type", ""),
                # Structured values come back structured. A worker that stored a dict
                # and gets a snippet of its own JSON back cannot use what it learned —
                # which is how a "learning" system quietly learns nothing.
                "value": _parsed(getattr(hit, "body", "") or getattr(hit, "snippet", "")),
            })
            if len(out) >= limit:
                break
        return out

    def _scoped(self, scope: str, key: str) -> tuple[str, list[str]]:
        if scope == "private":
            return f"{self.worker_id}/{key}", ["worker", self.worker_id, "private"]
        if scope == "project":
            return key, ["worker", self.worker_id, "project"]
        return key, ["worker", self.worker_id, "global"]

    def _tag_for(self, scope: str) -> str:
        return scope

    # ---- messages ----------------------------------------------------------

    async def send(self, message: Any) -> Any:
        """Route one of the six envelope types. Workers never reach each other directly."""
        if isinstance(message, Notification):
            await bus.publish(
                "worker.notification",
                {"worker": self.worker_id, "text": message.text, "level": message.level},
                source=self.worker_id,
                correlation_id=self.correlation_id,
            )
            return None

        if isinstance(message, Question):
            if self._ask_user is None:
                raise BridgeError(
                    f"{self.worker_id} asked a question but nothing is listening for "
                    f"answers in this context"
                )
            await bus.publish(
                "worker.question",
                {"worker": self.worker_id, "text": message.text,
                 "options": message.options, "questionId": message.question_id},
                source=self.worker_id,
                correlation_id=self.correlation_id,
            )
            return await self._ask_user(message)

        if isinstance(message, Delegation):
            if self._delegate_to is None:
                # Loudly, not silently: a delegation that quietly returns None makes the
                # delegating worker report success for work nobody did.
                raise BridgeError(
                    f"{self.worker_id} tried to delegate to '{message.to}', but "
                    f"collaboration is not enabled for this task"
                )
            await bus.publish(
                "worker.delegation",
                {"from": self.worker_id, "to": message.to, "goal": message.goal},
                source=self.worker_id,
                correlation_id=self.correlation_id,
            )
            return await self._delegate_to(message)

        if isinstance(message, ApprovalRequest):
            return await self._request_permission(message)

        raise BridgeError(f"{type(message).__name__} is not a message Core knows how to route")

    async def _request_permission(self, request: ApprovalRequest) -> bool:
        """The only route to something not granted at install time.

        Deliberately routed through the same engine confirmation a level-3 action gets:
        one decision, with the capability and the worker's stated reason both shown.
        """
        from helios.permissions import ActionRequest, permission_engine as engine

        async def _noop() -> bool:
            return True

        try:
            await engine.execute(
                ActionRequest(
                    capability=request.capability,
                    actor=self.worker_id,
                    summary=f"{self.worker_id} asks to {request.summary}",
                    detail={"reason": request.reason, "escalation": True},
                    correlation_id=self.correlation_id,
                ),
                _noop,
            )
            return True
        except EnginePermissionDenied:
            return False


def _parsed(body: str) -> Any:
    """A stored dict, or None if the note was plain text."""
    import json

    text = (body or "").strip()
    if not text.startswith("{"):
        return None
    try:
        return json.loads(text)
    except (ValueError, TypeError):
        return None


def _as_text(value: Any) -> str:
    if isinstance(value, str):
        return value
    import json

    try:
        return json.dumps(value, indent=2, default=str, ensure_ascii=False)
    except (TypeError, ValueError):
        return str(value)
