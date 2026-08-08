"""Corrections — how an installed worker gets better without being republished.

The requirement this exists for: "we can make the changes in the applications in the
marketplace and it would automatically learn from that."

A correction is **structured, not prose**. That is the whole design, and it is not a
style preference — it is the lesson from a real incident in this codebase. A worker's
conversational output written into memory gets recalled next turn, repeated, and
written back; a hallucination survives restarts because every turn re-records it. So a
correction is a typed triple:

    subject   what was being judged        "Zomato"
    was       what the worker concluded    "dining"
    should_be what the user says it is     "groceries"

Nothing free-form goes in. A correction that cannot be expressed as "you said X about
Y, it is actually Z" is feedback for a human, not a fact for a machine.

Corrections are scoped to the worker that received them and applied on the worker's own
terms — this module stores and retrieves; it never decides what a correction *means*.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

# A subject seen this many times with a consistent correction is settled: the worker
# should stop treating it as a judgement call and just apply it.
CONFIDENT_AFTER = 2


@dataclass(slots=True)
class Correction:
    subject: str
    should_be: str
    was: str = ""
    note: str = ""
    at: float = field(default_factory=time.time)

    @property
    def key(self) -> str:
        # Case- and space-insensitive: "Zomato ", "zomato" and "ZOMATO" are one merchant.
        return self.subject.strip().lower()

    def to_json(self) -> dict[str, Any]:
        return {"subject": self.subject, "was": self.was, "shouldBe": self.should_be,
                "note": self.note, "at": self.at}

    @classmethod
    def from_json(cls, raw: dict[str, Any]) -> Correction:
        return cls(
            subject=raw.get("subject", ""),
            should_be=raw.get("shouldBe", raw.get("should_be", "")),
            was=raw.get("was", ""),
            note=raw.get("note", ""),
            at=float(raw.get("at", 0.0)),
        )


class Corrections:
    """What this worker has been told it got wrong.

    Latest wins. A user who corrects the same subject twice has changed their mind or
    refined it, and the older answer is not evidence against the newer one.
    """

    def __init__(self, entries: list[Correction] | None = None) -> None:
        self._by_subject: dict[str, list[Correction]] = {}
        for entry in entries or []:
            self._by_subject.setdefault(entry.key, []).append(entry)
        for history in self._by_subject.values():
            history.sort(key=lambda c: c.at)

    def __len__(self) -> int:
        return sum(len(v) for v in self._by_subject.values())

    def add(self, correction: Correction) -> None:
        self._by_subject.setdefault(correction.key, []).append(correction)

    def for_subject(self, subject: str) -> Correction | None:
        history = self._by_subject.get(subject.strip().lower())
        return history[-1] if history else None

    def settled(self, subject: str) -> bool:
        """Corrected consistently more than once — apply it without deliberating."""
        history = self._by_subject.get(subject.strip().lower(), [])
        if len(history) < CONFIDENT_AFTER:
            return False
        return len({c.should_be.strip().lower() for c in history}) == 1

    def apply(self, subject: str, proposed: str) -> tuple[str, bool]:
        """The answer to use, and whether a correction changed it.

        Returning the flag matters: a worker should be able to say "you told me this
        one before" rather than silently producing a different answer than its own
        logic would give.
        """
        correction = self.for_subject(subject)
        if correction is None:
            return proposed, False
        return correction.should_be, correction.should_be.strip().lower() != proposed.strip().lower()

    def as_prompt(self, limit: int = 20) -> str:
        """The corrections as a block a model can be steered by.

        Only the settled ones and the most recent, and always as facts rather than as
        conversation — a model handed a transcript of past disagreements will
        re-litigate them.
        """
        latest = [history[-1] for history in self._by_subject.values()]
        latest.sort(key=lambda c: -c.at)
        if not latest:
            return ""
        lines = ["Corrections the user has made before. Treat these as settled:"]
        for correction in latest[:limit]:
            lines.append(f"- {correction.subject} is {correction.should_be}"
                         + (f" ({correction.note})" if correction.note else ""))
        return "\n".join(lines)
