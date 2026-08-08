"""Instantiating and running a worker.

The runtime owns the one calculation that matters:

    effective = manifest ∩ user grant ∩ level policy

and it does it *before* the worker exists, so the context handed in already reflects
the truth. A worker never sees the permissions it asked for — only the ones it has.
"""

from __future__ import annotations

import logging
from typing import Any

from helios.permissions.levels import CAPABILITIES, Level
from helios.workforce.bridge import BridgeError, HeliosBridge
from helios.workforce.package import WorkerPackage
from helios_worker.context import WorkerContext
from helios_worker.messages import TaskRequest, TaskResult

log = logging.getLogger(__name__)

# A worker that keeps raising is quarantined rather than failing inside every task that
# touches it. Three is enough to distinguish bad luck from a broken package.
FAILURES_BEFORE_QUARANTINE = 3


class WorkerHandle:
    """One loaded, running worker."""

    def __init__(
        self,
        package: WorkerPackage,
        granted: set[str],
        *,
        memory_agent: Any = None,
    ) -> None:
        self.package = package
        self.granted = frozenset(granted)
        self._memory = memory_agent
        self._instance: Any = None
        self._started = False
        self.failures = 0
        self.quarantined_because: str | None = None

    @property
    def id(self) -> str:
        return self.package.id

    @property
    def healthy(self) -> bool:
        return self.quarantined_because is None

    def context(
        self,
        *,
        correlation_id: str | None = None,
        task: TaskRequest | None = None,
        delegate_to: Any = None,
        ask_user: Any = None,
    ) -> WorkerContext:
        bridge = HeliosBridge(
            self.id,
            correlation_id=correlation_id,
            memory_agent=self._memory,
            delegate_to=delegate_to,
            ask_user=ask_user,
        )
        manifest = self.package.manifest
        return WorkerContext(
            worker_id=self.id,
            granted=set(self.granted),
            memory_access={
                "global": manifest.memory.global_,
                "project": manifest.memory.project,
                "private": manifest.memory.private,
            },
            bridge=bridge,
            task=task,
        )

    async def start(self, ctx: WorkerContext | None = None) -> None:
        if self._started:
            return
        worker_class = self.package.load()
        self._instance = worker_class()
        try:
            await self._instance.on_start(ctx or self.context())
        except Exception as exc:
            # A worker that cannot start is not a worker. Fail here, where it can be
            # reported against the package, rather than on someone's first task.
            self.quarantine(f"failed to start: {exc}")
            raise
        self._started = True

    async def run(self, task: TaskRequest, **context_kwargs: Any) -> Any:
        if not self.healthy:
            raise BridgeError(
                f"{self.id} is quarantined: {self.quarantined_because}"
            )
        ctx = self.context(task=task, **context_kwargs)
        if not self._started:
            await self.start(ctx)

        try:
            outcome = await self._instance.on_task(ctx, task)
        except BridgeError:
            # A refused permission or a missing model is the environment's problem,
            # not the package's — it must not count towards quarantine.
            raise
        except Exception as exc:
            self.failures += 1
            log.exception("%s raised while handling a task", self.id)
            if self.failures >= FAILURES_BEFORE_QUARANTINE:
                self.quarantine(f"raised {self.failures} times, most recently: {exc}")
            raise
        else:
            self.failures = 0
            return outcome

    async def call_tool(self, name: str, arguments: dict[str, Any], **context_kwargs: Any) -> Any:
        """Invoke one of the worker's declared tools directly."""
        tools = self.package.load().tools()
        if name not in tools:
            raise BridgeError(f"{self.id} has no tool called '{name}'")
        if not self._started:
            await self.start()
        ctx = self.context(**context_kwargs)
        return await getattr(self._instance, name)(ctx, **arguments)

    def quarantine(self, reason: str) -> None:
        log.warning("quarantining %s — %s", self.id, reason)
        self.quarantined_because = reason

    def revive(self) -> None:
        self.quarantined_because = None
        self.failures = 0

    def tool_schemas(self) -> list[dict[str, Any]]:
        """OpenAI-shaped schemas for the tools this worker can *actually* use.

        Tools whose permissions were not granted are left out entirely rather than
        offered and then refused — a model handed a tool it cannot use will keep
        reaching for it, and the user sees a worker that argues with itself.
        """
        schemas = []
        for spec in self.package.load().tools().values():
            if not set(spec["permissions"]) <= self.granted:
                continue
            schemas.append({
                "type": "function",
                "function": {
                    "name": f"{self.id}::{spec['name']}",
                    "description": spec["description"],
                    "parameters": spec["parameters"],
                },
            })
        return schemas


def effective_permissions(package: WorkerPackage, user_granted: set[str]) -> set[str]:
    """manifest ∩ grant ∩ policy.

    The policy term is what stops a stale grant from outliving the rule that allowed it:
    if a capability is later raised to level 4, a worker holding an old grant loses it
    without anyone having to remember to revoke.
    """
    requested = {p.id for p in package.manifest.permissions}
    allowed = set()
    for capability in requested & set(user_granted):
        spec = CAPABILITIES.get(capability)
        if spec is None:
            continue
        if spec.level >= Level.CRITICAL:
            log.warning(
                "%s holds a grant for %s, which is now level 4 — dropping it",
                package.id, capability,
            )
            continue
        allowed.add(capability)
    return allowed
