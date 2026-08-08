"""The Worker base class and the @tool decorator.

A worker is a class with tools. Core discovers the tools by inspecting the class, so a
package does not register anything, does not import Helios, and cannot run code at
import time to get itself noticed.
"""

from __future__ import annotations

import inspect
from collections.abc import Awaitable, Callable
from typing import Any

from helios_worker.context import WorkerContext
from helios_worker.messages import Outcome, TaskRequest, TaskResult


class ToolError(Exception):
    """A tool failed in a way the user should see, phrased for a human."""


def tool(
    description: str,
    *,
    permissions: tuple[str, ...] | list[str] = (),
    reversible: bool = True,
) -> Callable[[Callable[..., Awaitable[Any]]], Callable[..., Awaitable[Any]]]:
    """Mark a method as callable by Core.

    `permissions` must be a subset of what the manifest declares. The runtime checks
    that at load time rather than at call time — a package whose tools need more than
    the manifest admits is refused outright, because the alternative is discovering the
    mismatch halfway through someone's task.

    The description is handed to the model as the tool's schema, so it is written for a
    model to choose from, not for a developer to read.
    """

    def decorate(fn: Callable[..., Awaitable[Any]]) -> Callable[..., Awaitable[Any]]:
        if not inspect.iscoroutinefunction(fn):
            raise TypeError(f"tool '{fn.__name__}' must be async")

        signature = inspect.signature(fn)
        params = list(signature.parameters)
        if params[:2] != ["self", "ctx"]:
            raise TypeError(
                f"tool '{fn.__name__}' must take (self, ctx, ...) — ctx is how it "
                f"reaches the machine, and a tool without it can do nothing useful"
            )

        fn.__helios_tool__ = {  # type: ignore[attr-defined]
            "name": fn.__name__,
            "description": description,
            "permissions": tuple(permissions),
            "reversible": reversible,
            "parameters": _schema(signature),
        }
        return fn

    return decorate


def _schema(signature: inspect.Signature) -> dict[str, Any]:
    """Build a JSON-schema-ish parameter block from the annotations.

    Derived from the signature rather than declared separately, so the schema cannot
    drift from the code it describes.
    """
    types = {str: "string", int: "integer", float: "number", bool: "boolean",
             list: "array", dict: "object"}
    properties: dict[str, Any] = {}
    required: list[str] = []

    for name, param in signature.parameters.items():
        if name in ("self", "ctx"):
            continue
        annotation = param.annotation
        properties[name] = {
            "type": types.get(annotation, "string"),
            "description": "",
        }
        if param.default is inspect.Parameter.empty:
            required.append(name)

    return {"type": "object", "properties": properties, "required": required}


class Worker:
    """Subclass this. Set `id` to match worker.yaml, add @tool methods, and implement
    `on_task` if the worker needs to do more than expose tools.

    Deliberately has no __init__ requirements: Core constructs workers with no
    arguments, so a package cannot demand configuration that the installer has no way
    to supply.
    """

    id: str = ""

    async def on_start(self, ctx: WorkerContext) -> None:
        """Called once when the worker is first loaded. Keep it cheap — a slow start
        is paid by whoever happens to trigger the first task."""

    async def on_task(self, ctx: WorkerContext, task: TaskRequest) -> Outcome:
        """Handle a task. The default asks the model with this worker's own tools
        available, which is enough for most workers; override when the job has a shape
        that tool-calling alone does not capture."""
        answer = await ctx.think(task.goal)
        return TaskResult(summary=answer)

    async def on_message(self, ctx: WorkerContext, message: Any) -> Any:
        """Another worker's result, or an answer to a question this worker asked."""
        return None

    async def on_stop(self, ctx: WorkerContext) -> None:
        """Release anything held. Called on disable and uninstall."""

    # ---- discovery, used by the runtime -------------------------------------

    @classmethod
    def tools(cls) -> dict[str, dict[str, Any]]:
        found: dict[str, dict[str, Any]] = {}
        for name in dir(cls):
            member = getattr(cls, name, None)
            spec = getattr(member, "__helios_tool__", None)
            if spec is not None:
                found[spec["name"]] = spec
        return found

    @classmethod
    def required_permissions(cls) -> set[str]:
        """Every permission any of this worker's tools needs."""
        return {p for spec in cls.tools().values() for p in spec["permissions"]}
