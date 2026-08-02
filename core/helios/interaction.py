"""Asking the user something in the middle of a plan.

A plan that can only run start-to-finish has to guess. "Search YouTube, open the first
result, is this the one you meant?" needs a way to stop, ask, and carry the answer into
the next step — and to let the user redirect it entirely from that point.

Same shape as a permission prompt: publish, await a future, resolve from the API. Kept
separate because the two mean different things. A permission prompt asks *may I*; this
asks *which one*, and declining it is an answer rather than a refusal.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from helios.bus import bus

log = logging.getLogger(__name__)

# Long enough to go and look at what it opened, short enough that a forgotten plan
# does not sit holding resources all afternoon.
ANSWER_TIMEOUT = 300.0


@dataclass(slots=True)
class Question:
    id: str
    text: str
    options: list[str] = field(default_factory=list)
    asked_by: str = "planner"
    correlation_id: str | None = None
    asked_at: float = field(default_factory=time.time)

    def to_json(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "text": self.text,
            "options": self.options,
            "askedBy": self.asked_by,
            "askedAt": self.asked_at,
            "timeout": ANSWER_TIMEOUT,
        }


class AskedAndUnanswered(Exception):
    """Nobody answered. The plan should stop rather than guess."""


class Interaction:
    def __init__(self) -> None:
        self._pending: dict[str, tuple[Question, asyncio.Future[str]]] = {}

    async def ask(
        self,
        text: str,
        *,
        options: list[str] | None = None,
        asked_by: str = "planner",
        correlation_id: str | None = None,
    ) -> str:
        question = Question(
            id=uuid.uuid4().hex[:10],
            text=text.strip(),
            options=[o for o in (options or []) if o.strip()],
            asked_by=asked_by,
            correlation_id=correlation_id,
        )

        loop = asyncio.get_running_loop()
        future: asyncio.Future[str] = loop.create_future()
        self._pending[question.id] = (question, future)

        await bus.publish(
            "question.asked",
            question.to_json(),
            source=asked_by,
            correlation_id=correlation_id,
        )

        try:
            answer = await asyncio.wait_for(future, timeout=ANSWER_TIMEOUT)
        except TimeoutError:
            await bus.publish(
                "question.expired",
                {"id": question.id},
                source=asked_by,
                correlation_id=correlation_id,
            )
            raise AskedAndUnanswered(
                f"asked '{text}' but got no answer within {ANSWER_TIMEOUT:.0f}s"
            ) from None
        finally:
            self._pending.pop(question.id, None)

        await bus.publish(
            "question.answered",
            {"id": question.id, "answer": answer},
            source=asked_by,
            correlation_id=correlation_id,
        )
        return answer

    def answer(self, question_id: str, text: str) -> bool:
        entry = self._pending.get(question_id)
        if entry is None or entry[1].done():
            return False
        entry[1].set_result(text)
        return True

    def pending(self) -> list[dict[str, Any]]:
        return [q.to_json() for q, _ in self._pending.values()]


interaction = Interaction()
