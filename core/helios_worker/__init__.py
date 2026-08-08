"""The Helios Worker SDK — what a worker package imports.

A separate top-level package, not part of `helios`, because a worker author should be
able to `pip install helios-worker`, write and unit-test a worker offline, and never
depend on Helios internals. The moment workers import Core directly, Core stops being
able to change and the permission boundary becomes a suggestion.

The whole surface is four things:

    Worker      the base class a package subclasses
    tool        marks a method as callable, with the permissions it needs
    Context     the only door to the machine — files, browser, memory, models
    messages    TaskResult, Question, Delegation, Notification, ApprovalRequest

Everything a worker does with the outside world goes through `ctx`. There is no
`open()`, no `requests`, no `subprocess`. That is not politeness — the runtime blocks
those imports, because a worker that can reach the filesystem directly makes every
permission the user granted meaningless.
"""

from __future__ import annotations

from helios_worker.messages import (
    ApprovalRequest,
    Delegation,
    Notification,
    Question,
    TaskRequest,
    TaskResult,
)
from helios_worker.worker import Worker, tool

__all__ = [
    "Worker",
    "tool",
    "TaskRequest",
    "TaskResult",
    "Question",
    "Delegation",
    "Notification",
    "ApprovalRequest",
]

__version__ = "1.0.0"
