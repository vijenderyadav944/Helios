"""The sandboxed half of a worker — runs in its own process.

Started as `python -m helios_worker._child <package-root>`. It loads the worker and
serves one request at a time over stdin/stdout, as newline-delimited JSON.

The important property: **this process holds no permissions and makes no decisions.**
Every `ctx` call becomes a message to the parent, which checks the grant, runs the
skill and sends back a result. A worker that subverts this process entirely can still
only *ask* — the parent is what says no. That is the difference between a sandbox and
a suggestion.

stdout is the wire, so anything the worker prints would corrupt the protocol. stdout is
rebound to stderr at startup for exactly that reason.
"""

from __future__ import annotations

import asyncio
import json
import sys
import traceback
from typing import Any

# Bind the real stdout before anything else can print to it.
_WIRE = sys.stdout
sys.stdout = sys.stderr


def _send(message: dict[str, Any]) -> None:
    _WIRE.write(json.dumps(message, default=str) + "\n")
    _WIRE.flush()


class ParentBridge:
    """Implements the SDK's CoreBridge by asking the parent to do everything."""

    def __init__(self, reader: asyncio.StreamReader | None = None) -> None:
        self._next = 0
        self._pending: dict[int, asyncio.Future] = {}

    async def _request(self, op: str, **payload: Any) -> Any:
        self._next += 1
        rid = self._next
        loop = asyncio.get_running_loop()
        future: asyncio.Future = loop.create_future()
        self._pending[rid] = future
        _send({"type": "request", "id": rid, "op": op, **payload})
        return await future

    def resolve(self, rid: int, result: Any, error: str | None) -> None:
        future = self._pending.pop(rid, None)
        if future is None or future.done():
            return
        if error:
            # Surfaces inside the worker as an ordinary exception, so a refused
            # permission is something it can catch and explain rather than a crash.
            future.set_exception(RuntimeError(error))
        else:
            future.set_result(result)

    async def call_skill(self, name: str, **kwargs: Any) -> Any:
        return await self._request("skill", name=name, args=kwargs)

    async def ask_model(self, prompt: str, *, task: str = "reasoning", system: str | None = None) -> str:
        return await self._request("model", prompt=prompt, task=task, system=system)

    async def remember(self, scope: str, key: str, value: Any) -> None:
        await self._request("remember", scope=scope, key=key, value=value)

    async def recall(self, scope: str, query: str, limit: int) -> list[dict[str, Any]]:
        return await self._request("recall", scope=scope, query=query, limit=limit)

    async def send(self, message: Any) -> Any:
        return await self._request(
            "message",
            kind=getattr(message, "kind", type(message).__name__),
            payload={k: getattr(message, k) for k in getattr(message, "__slots__", ())},
        )


async def main() -> None:
    from helios_worker.context import WorkerContext
    from helios_worker.messages import TaskRequest

    root = sys.argv[1]
    sys.path.insert(0, root)

    # Imported here, not at module scope: a package that fails to load should report a
    # clean error over the wire rather than killing the process before it can speak.
    from helios.workforce.package import WorkerPackage

    package = WorkerPackage.open(root)
    worker_class = package.load()
    instance = worker_class()

    bridge = ParentBridge()

    # A thread, not `loop.connect_read_pipe`. On Windows the Proactor loop cannot wrap
    # stdin as a stream at all — it raises deep inside the transport — and a sandbox
    # that only works on Linux is not a sandbox for this product.
    lines: asyncio.Queue[str] = asyncio.Queue()
    loop = asyncio.get_running_loop()

    def _pump_stdin() -> None:
        for raw in sys.stdin:
            loop.call_soon_threadsafe(lines.put_nowait, raw)
        loop.call_soon_threadsafe(lines.put_nowait, "")

    import threading

    threading.Thread(target=_pump_stdin, daemon=True).start()

    _send({"type": "ready", "id": package.id, "tools": sorted(worker_class.tools())})

    ctx: WorkerContext | None = None
    while True:
        line = await lines.get()
        if not line:
            break
        try:
            message = json.loads(line)
        except ValueError:
            continue

        kind = message.get("type")

        if kind == "response":
            bridge.resolve(message["id"], message.get("result"), message.get("error"))
            continue

        if kind == "configure":
            ctx = WorkerContext(
                worker_id=package.id,
                granted=set(message.get("granted", [])),
                memory_access=message.get("memory", {}),
                bridge=bridge,
            )
            _send({"type": "configured", "id": message.get("id")})
            continue

        if kind in ("task", "tool") and ctx is not None:
            asyncio.create_task(_run(kind, message, instance, ctx))
            continue

        if kind == "stop":
            break


async def _run(kind: str, message: dict[str, Any], instance: Any, ctx: Any) -> None:
    rid = message.get("id")
    try:
        if kind == "tool":
            result = await getattr(instance, message["name"])(ctx, **message.get("args", {}))
        else:
            from helios_worker.messages import TaskRequest

            task = TaskRequest(goal=message.get("goal", ""), inputs=message.get("inputs", {}))
            outcome = await instance.on_task(ctx, task)
            result = {
                "kind": getattr(outcome, "kind", "result"),
                "summary": getattr(outcome, "summary", None),
                "text": getattr(outcome, "text", None),
                "data": getattr(outcome, "data", {}),
                "sources": getattr(outcome, "sources", []),
            }
        _send({"type": "done", "id": rid, "result": result})
    except Exception as exc:
        _send({"type": "done", "id": rid, "error": f"{type(exc).__name__}: {exc}",
               "traceback": traceback.format_exc()[-1200:]})


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except Exception as exc:  # pragma: no cover - startup failure path
        _send({"type": "fatal", "error": f"{type(exc).__name__}: {exc}"})
        sys.exit(1)
