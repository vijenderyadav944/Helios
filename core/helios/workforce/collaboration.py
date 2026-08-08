"""Routing work between workers.

Workers never call each other. A delegation is a message to Core, which decides who is
capable, checks the budget, records the edge, and runs it. That indirection is what
makes a team auditable and what stops two workers delegating to each other forever.

Team assembly is matching, not a hardcoded list: installing a better analyst changes who
gets the research with no edit to the worker that asked for it.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any

from helios.bus import bus
from helios.workforce.bridge import BridgeError
from helios_worker.messages import Delegation, Question, TaskRequest, TaskResult

log = logging.getLogger(__name__)

# A chain deeper than this is a worker that cannot finish its own job. Bounded by Core
# refusing, not by workers being reasonable.
MAX_DEPTH = 4
MAX_TASKS = 24


@dataclass
class TaskNode:
    task: TaskRequest
    worker_id: str
    depth: int = 0
    status: str = "pending"
    # Surfaced so the UI can show which workers ran isolated and which did not.
    isolated: bool = False
    outcome: Any = None
    error: str | None = None
    started: float = field(default_factory=time.time)
    children: list[str] = field(default_factory=list)


class TooDeep(BridgeError):
    """A delegation chain exceeded its budget."""


class Collaboration:
    """One task tree. Created per user goal, discarded when it finishes."""

    def __init__(self, installed: Any, *, memory_agent: Any = None, ask_user: Any = None) -> None:
        self.installed = installed
        self._memory = memory_agent
        self._ask_user = ask_user
        self.nodes: dict[str, TaskNode] = {}

    # ---- matching -----------------------------------------------------------

    def candidates(self, want: str) -> list[dict[str, Any]]:
        """Who could take this? An exact id wins; otherwise score on declared expertise.

        Deliberately simple and explainable. A worker is chosen because its role, goals
        or skills mention the words in the request — which the user can inspect and
        argue with, unlike an embedding score.
        """
        workers = self.installed.list(enabled_only=True)
        exact = [w for w in workers if w["id"] == want]
        if exact:
            return exact

        terms = {t for t in want.lower().replace("-", " ").split() if len(t) > 3}
        scored: list[tuple[int, dict[str, Any]]] = []
        for worker in workers:
            haystack = f"{worker['name']} {worker['id']} {worker['description']}".lower()
            score = sum(1 for term in terms if term in haystack)
            if score:
                scored.append((score, worker))
        return [w for _, w in sorted(scored, key=lambda pair: -pair[0])]

    # ---- running ------------------------------------------------------------

    async def run(self, worker_id: str, goal: str, *, inputs: dict | None = None,
                  parent: TaskNode | None = None, correlation_id: str | None = None) -> Any:
        depth = (parent.depth + 1) if parent else 0
        if depth > MAX_DEPTH:
            raise TooDeep(
                f"delegation reached depth {depth}; a chain this long means a worker is "
                f"passing on work it should be doing"
            )
        if len(self.nodes) >= MAX_TASKS:
            raise TooDeep(f"this goal has already produced {len(self.nodes)} tasks")

        matches = self.candidates(worker_id)
        if not matches:
            raise BridgeError(
                f"no installed worker matches '{worker_id}'. Install one, or ask for a "
                f"capability rather than a name."
            )
        chosen = matches[0]["id"]

        task = TaskRequest(
            goal=goal,
            inputs=inputs or {},
            root_id=parent.task.root_id if parent else "",
            parent_id=parent.task.task_id if parent else None,
        )
        node = TaskNode(task=task, worker_id=chosen, depth=depth)
        self.nodes[task.task_id] = node
        if parent:
            parent.children.append(task.task_id)

        await bus.publish(
            "worker.task.started",
            {"taskId": task.task_id, "worker": chosen, "goal": goal, "depth": depth},
            source="workforce", correlation_id=correlation_id,
        )

        # `runner`, not `handle`: anything Helios did not ship runs in a subprocess.
        # The safe path is the default, so a caller cannot forget to ask for it.
        runner, isolated = self.installed.runner(chosen, memory_agent=self._memory)
        node.status = "running"
        node.isolated = isolated
        try:
            if isolated:
                # A sandboxed worker cannot delegate or ask mid-task yet — those need
                # the request to travel back out through the pipe. It returns a result
                # or it fails; it does not silently skip the step.
                outcome = await runner.run_task(task.goal, task.inputs)
            else:
                outcome = await runner.run(
                    task,
                    correlation_id=correlation_id,
                    delegate_to=self._delegator(node, correlation_id),
                    ask_user=self._ask_user,
                )
        except Exception as exc:
            node.status, node.error = "failed", str(exc)
            await bus.publish(
                "worker.task.failed",
                {"taskId": task.task_id, "worker": chosen, "error": str(exc)},
                source="workforce", correlation_id=correlation_id,
            )
            raise

        node.status, node.outcome = "done", outcome
        await bus.publish(
            "worker.task.finished",
            {"taskId": task.task_id, "worker": chosen,
             "summary": getattr(outcome, "summary", "")[:200]},
            source="workforce", correlation_id=correlation_id,
        )
        return outcome

    def _delegator(self, parent: TaskNode, correlation_id: str | None):
        """The callback a worker's ctx.delegate lands on."""

        async def delegate(message: Delegation) -> Any:
            outcome = await self.run(
                message.to, message.goal,
                inputs=message.inputs, parent=parent, correlation_id=correlation_id,
            )
            # Hand back the data rather than the envelope: the delegating worker asked a
            # question, not for a protocol object.
            if isinstance(outcome, TaskResult):
                return {"summary": outcome.summary, **outcome.data}
            if isinstance(outcome, Question):
                # A sub-worker asking the user mid-delegation would jump the queue.
                # Surface it as an unanswered branch instead.
                return {"unanswered": outcome.text}
            return outcome

        return delegate

    # ---- reporting ----------------------------------------------------------

    def tree(self) -> list[dict[str, Any]]:
        return [
            {
                "taskId": task_id,
                "worker": node.worker_id,
                "goal": node.task.goal,
                "status": node.status,
                "depth": node.depth,
                "children": node.children,
                "error": node.error,
                "summary": getattr(node.outcome, "summary", None),
            }
            for task_id, node in self.nodes.items()
        ]
