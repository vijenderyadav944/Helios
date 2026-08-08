"""Running a worker in its own process, with the parent holding every permission.

The in-process import guard catches honest mistakes. It is not a security boundary: any
package that really wants `socket` can reach it through `getattr`, a C extension, or a
dependency the guard never sees. Third-party packages are the largest attack surface
this product will ever have, so untrusted workers run here instead.

What the child gets: a Python process, the package directory, and a pipe.
What the child does not get: the grant list as authority, the skill registry, the audit
log, the model keys, or the ability to do anything except ask.

Every `ctx` call arrives here as a request. This process checks the grant, runs it
through the same gate a built-in agent uses, and sends back a result. A compromised
child can ask for anything it likes and still get nothing it was not granted.
"""

from __future__ import annotations

import asyncio
import json
import logging
import sys
from typing import Any

from helios.workforce.bridge import BridgeError, HeliosBridge
from helios.workforce.package import WorkerPackage

log = logging.getLogger(__name__)

# A worker that has not finished in this long is not going to. Enforced by the parent,
# because a child cannot be trusted to time itself out.
TASK_TIMEOUT = 180.0
STARTUP_TIMEOUT = 30.0
# Bounded so a child cannot exhaust the parent's memory by replying with a huge payload.
MAX_MESSAGE_BYTES = 4 * 1024 * 1024


class SandboxError(BridgeError):
    """The sandboxed worker could not be run, or misbehaved."""


class SandboxedWorker:
    """A worker in a subprocess. The parent decides; the child asks."""

    def __init__(
        self,
        package: WorkerPackage,
        granted: set[str],
        *,
        memory_agent: Any = None,
        correlation_id: str | None = None,
    ) -> None:
        self.package = package
        self.granted = frozenset(granted)
        self._bridge = HeliosBridge(
            package.id, correlation_id=correlation_id, memory_agent=memory_agent
        )
        self._process: asyncio.subprocess.Process | None = None
        self._results: dict[int, asyncio.Future] = {}
        self._events: dict[str, asyncio.Future] = {}
        self._pump: asyncio.Task | None = None
        self._next = 0
        self.tools: list[str] = []

    @property
    def running(self) -> bool:
        return self._process is not None and self._process.returncode is None

    # ---- lifecycle ----------------------------------------------------------

    async def start(self) -> None:
        if self.running:
            return
        self._process = await asyncio.create_subprocess_exec(
            sys.executable, "-m", "helios_worker._child", str(self.package.root),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            # No inherited environment secrets: the child never needs a model key,
            # because it never calls a model itself.
            env=_clean_env(),
            cwd=str(self.package.root),
        )
        self._pump = asyncio.create_task(self._read_loop())

        ready = await self._await("ready", STARTUP_TIMEOUT)
        self.tools = ready.get("tools", [])

        await self._write({
            "type": "configure",
            "id": 0,
            "granted": sorted(self.granted),
            "memory": {
                "global": self.package.manifest.memory.global_,
                "project": self.package.manifest.memory.project,
                "private": self.package.manifest.memory.private,
            },
        })
        await self._await("configured", STARTUP_TIMEOUT)

    async def stop(self) -> None:
        if self._process is None:
            return
        try:
            await self._write({"type": "stop"})
            await asyncio.wait_for(self._process.wait(), timeout=5)
        except (asyncio.TimeoutError, Exception):
            # A child that will not exit is killed. Politeness has a deadline.
            with_suppress = getattr(self._process, "kill", None)
            if with_suppress:
                try:
                    self._process.kill()
                except ProcessLookupError:
                    pass
        finally:
            if self._pump:
                self._pump.cancel()
            self._process = None

    # ---- calling ------------------------------------------------------------

    async def call_tool(self, name: str, args: dict[str, Any], timeout: float = TASK_TIMEOUT) -> Any:
        # Start first: the tool list comes from the child's own inspection, so checking
        # it before the child exists rejects every call.
        if not self.running:
            await self.start()
        if name not in self.tools:
            raise SandboxError(
                f"{self.package.id} has no tool called '{name}' — it offers "
                f"{', '.join(self.tools) or 'none'}"
            )
        return await self._dispatch({"type": "tool", "name": name, "args": args}, timeout)

    async def run_task(self, goal: str, inputs: dict[str, Any] | None = None,
                       timeout: float = TASK_TIMEOUT) -> Any:
        return await self._dispatch(
            {"type": "task", "goal": goal, "inputs": inputs or {}}, timeout
        )

    async def _dispatch(self, message: dict[str, Any], timeout: float) -> Any:
        if not self.running:
            await self.start()
        self._next += 1
        rid = self._next
        future: asyncio.Future = asyncio.get_running_loop().create_future()
        self._results[rid] = future

        await self._write({**message, "id": rid})
        try:
            return await asyncio.wait_for(future, timeout=timeout)
        except asyncio.TimeoutError:
            # The child is not asked nicely to stop — it is terminated. A worker that
            # ignores its budget is exactly the case this exists for.
            log.warning("%s exceeded %.0fs; terminating", self.package.id, timeout)
            await self.stop()
            raise SandboxError(
                f"{self.package.id} did not finish within {timeout:.0f}s and was stopped"
            ) from None
        finally:
            self._results.pop(rid, None)

    # ---- the wire -----------------------------------------------------------

    async def _write(self, message: dict[str, Any]) -> None:
        if self._process is None or self._process.stdin is None:
            raise SandboxError("the sandboxed worker is not running")
        self._process.stdin.write((json.dumps(message, default=str) + "\n").encode())
        await self._process.stdin.drain()

    async def _read_loop(self) -> None:
        assert self._process and self._process.stdout
        while True:
            line = await self._process.stdout.readline()
            if not line:
                break
            if len(line) > MAX_MESSAGE_BYTES:
                log.warning("%s sent an oversized message; dropping", self.package.id)
                continue
            try:
                message = json.loads(line)
            except ValueError:
                continue
            asyncio.create_task(self._handle(message))

        # The child died. Anything waiting on it must fail rather than hang forever.
        # The events are cleared too, so a later restart waits for a fresh `ready`
        # rather than resolving instantly against the dead process's handshake.
        for future in list(self._results.values()):
            if not future.done():
                future.set_exception(SandboxError(f"{self.package.id} exited unexpectedly"))
        self._results.clear()
        self._events.clear()

    async def _handle(self, message: dict[str, Any]) -> None:
        kind = message.get("type")

        if kind == "done":
            future = self._results.get(message.get("id", -1))
            if future and not future.done():
                if message.get("error"):
                    future.set_exception(SandboxError(message["error"]))
                else:
                    future.set_result(message.get("result"))
            return

        if kind in ("ready", "configured", "fatal"):
            self._events.setdefault(kind, asyncio.get_running_loop().create_future())
            future = self._events[kind]
            if not future.done():
                future.set_result(message)
            return

        if kind == "request":
            await self._serve(message)

    async def _serve(self, message: dict[str, Any]) -> None:
        """The child asked for something. This is where the parent says yes or no."""
        rid = message.get("id")
        op = message.get("op")
        try:
            if op == "skill":
                result = await self._bridge.call_skill(message["name"], **message.get("args", {}))
            elif op == "model":
                result = await self._bridge.ask_model(
                    message["prompt"], task=message.get("task", "reasoning"),
                    system=message.get("system"),
                )
            elif op == "remember":
                await self._bridge.remember(message["scope"], message["key"], message["value"])
                result = None
            elif op == "recall":
                result = await self._bridge.recall(
                    message["scope"], message["query"], message.get("limit", 5)
                )
            else:
                raise SandboxError(f"'{op}' is not something a worker may ask for")
        except Exception as exc:
            await self._write({"type": "response", "id": rid, "error": str(exc)})
            return
        await self._write({"type": "response", "id": rid, "result": result})

    async def _await(self, kind: str, timeout: float) -> dict[str, Any]:
        future = self._events.setdefault(kind, asyncio.get_running_loop().create_future())
        try:
            return await asyncio.wait_for(future, timeout=timeout)
        except asyncio.TimeoutError:
            stderr = b""
            if self._process and self._process.stderr:
                try:
                    stderr = await asyncio.wait_for(self._process.stderr.read(2000), 1.0)
                except asyncio.TimeoutError:
                    pass
            await self.stop()
            raise SandboxError(
                f"{self.package.id} did not start within {timeout:.0f}s. "
                f"{stderr.decode(errors='replace')[-400:]}"
            ) from None


def _clean_env() -> dict[str, str]:
    """The child's environment, with anything secret removed.

    It cannot call a model or reach a paid API — the parent does that on its behalf —
    so there is no reason for a key to exist in that process at all.
    """
    import os

    unsafe = ("KEY", "TOKEN", "SECRET", "PASSWORD", "CREDENTIAL")
    return {
        k: v for k, v in os.environ.items()
        if not any(marker in k.upper() for marker in unsafe)
    }
