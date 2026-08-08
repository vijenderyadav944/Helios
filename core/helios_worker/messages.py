"""The collaboration protocol.

Six envelope types, and workers never send them to each other directly — every one is
routed by Helios Core. That indirection is what makes the system auditable: there is a
single place where "worker A asked worker B to do X" is recorded, permission-checked
and budget-counted. Direct calls would be faster and would destroy all three.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any, Literal


def _id() -> str:
    return uuid.uuid4().hex[:12]


@dataclass(slots=True)
class TaskRequest:
    """Core → Worker. Do this piece of work."""

    goal: str
    task_id: str = field(default_factory=_id)
    # Ties every message in one tree together, so a whole job can be traced or cancelled.
    root_id: str = ""
    parent_id: str | None = None
    inputs: dict[str, Any] = field(default_factory=dict)
    # Bounds carried with the work rather than enforced by good behaviour: a runaway
    # delegation chain is stopped by Core refusing, not by a worker being reasonable.
    budget: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.root_id:
            self.root_id = self.task_id

    def get(self, key: str, default: Any = None) -> Any:
        return self.inputs.get(key, default)


@dataclass(slots=True)
class TaskResult:
    """Worker → Core. Finished, with something a person can read and something a
    machine can use. Both are required: a summary with no data cannot be built on, and
    data with no summary cannot be reported."""

    summary: str
    data: dict[str, Any] = field(default_factory=dict)
    # What the worker actually observed, so a later claim can be checked against it.
    sources: list[str] = field(default_factory=list)
    confident: bool = True

    kind: Literal["result"] = "result"


@dataclass(slots=True)
class Question:
    """Worker → Core → User. Blocks this branch until answered.

    A worker that guesses instead of asking is the failure mode this exists to prevent.
    The answer is routed back to the step that asked, so "yes" resolves against the
    question rather than arriving as a fresh, meaningless instruction.
    """

    text: str
    options: list[str] = field(default_factory=list)
    question_id: str = field(default_factory=_id)

    kind: Literal["question"] = "question"


@dataclass(slots=True)
class Delegation:
    """Worker → Core → Worker. Hand a sub-goal to someone better suited.

    `to` may name a worker id, or a capability ("someone who can do market research").
    Naming a capability is preferred: it keeps the team composable, so installing a
    better analyst changes who gets the work with no edit to the delegating worker.
    """

    to: str
    goal: str
    inputs: dict[str, Any] = field(default_factory=dict)
    wait: bool = True

    kind: Literal["delegation"] = "delegation"


@dataclass(slots=True)
class Notification:
    """Any → Core. Non-blocking; shows in the activity feed and nowhere else."""

    text: str
    level: Literal["info", "warn", "error"] = "info"

    kind: Literal["notification"] = "notification"


@dataclass(slots=True)
class ApprovalRequest:
    """Worker → Core → User. The only route to doing something not already granted.

    There is no runtime permission escalation. A worker asks, the user decides once,
    with the same one-look preview a plan gets — and the grant is recorded against the
    worker and its version.
    """

    capability: str
    reason: str
    summary: str
    request_id: str = field(default_factory=_id)

    kind: Literal["approval"] = "approval"


# What a worker's on_task may return.
Outcome = TaskResult | Question | Delegation | ApprovalRequest
