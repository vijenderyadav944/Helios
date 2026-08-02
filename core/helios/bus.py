"""The event bus every agent speaks through.

Agents never call each other directly. They publish typed events onto topics and
subscribe to what they care about. That keeps agents independently testable, makes the
whole system observable from one place, and means the HUD can render what is happening
just by tailing the bus.

Topic convention: `domain.subject.verb` — `agent.health.reading`, `action.requested`,
`permission.prompt`. Subscribers may use a trailing `*` wildcard: `agent.*`.
"""

from __future__ import annotations

import asyncio
import fnmatch
import logging
import time
import uuid
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

log = logging.getLogger(__name__)

Handler = Callable[["Event"], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class Event:
    topic: str
    payload: dict[str, Any] = field(default_factory=dict)
    source: str = "system"
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    ts: float = field(default_factory=time.time)
    # Ties a chain of events back to the user request that caused it, so the HUD can
    # draw a single flare for one command rather than a dozen unrelated sparks.
    correlation_id: str | None = None

    def to_json(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "topic": self.topic,
            "payload": self.payload,
            "source": self.source,
            "ts": self.ts,
            "correlationId": self.correlation_id,
        }


@dataclass(slots=True)
class _Sub:
    pattern: str
    handler: Handler
    name: str


class EventBus:
    """In-process async pub/sub with a bounded replay buffer.

    Handlers run concurrently and are isolated: one raising does not stop the others,
    and never propagates back to the publisher.
    """

    def __init__(self, history: int = 500) -> None:
        self._subs: list[_Sub] = []
        self._history: deque[Event] = deque(maxlen=history)
        self._lock = asyncio.Lock()

    def subscribe(self, pattern: str, handler: Handler, name: str | None = None) -> Callable[[], None]:
        sub = _Sub(pattern, handler, name or getattr(handler, "__qualname__", "anon"))
        self._subs.append(sub)

        def unsubscribe() -> None:
            with suppress_value_error():
                self._subs.remove(sub)

        return unsubscribe

    async def publish(
        self,
        topic: str,
        payload: dict[str, Any] | None = None,
        *,
        source: str = "system",
        correlation_id: str | None = None,
    ) -> Event:
        event = Event(
            topic=topic,
            payload=payload or {},
            source=source,
            correlation_id=correlation_id,
        )
        await self.emit(event)
        return event

    async def emit(self, event: Event) -> None:
        async with self._lock:
            self._history.append(event)
            matched = [s for s in self._subs if _matches(s.pattern, event.topic)]

        if not matched:
            return

        results = await asyncio.gather(
            *(s.handler(event) for s in matched), return_exceptions=True
        )
        for sub, result in zip(matched, results, strict=True):
            if isinstance(result, Exception):
                log.exception(
                    "subscriber %s failed on %s", sub.name, event.topic, exc_info=result
                )

    def recent(self, pattern: str = "*", limit: int = 100) -> list[Event]:
        events = [e for e in self._history if _matches(pattern, e.topic)]
        return events[-limit:]


def _matches(pattern: str, topic: str) -> bool:
    return pattern == "*" or fnmatch.fnmatchcase(topic, pattern)


class suppress_value_error:
    def __enter__(self) -> None:
        return None

    def __exit__(self, exc_type: type[BaseException] | None, *_: object) -> bool:
        return exc_type is ValueError


# One bus per process. Agents import this rather than threading it through constructors.
bus = EventBus()
