"""An offline harness for worker authors.

Without this, testing a worker means running Helios, installing the package, granting
permissions and spending money on a model — so authors would not test, and the registry
would fill with packages that break on first use. A fake context makes a worker a
plain unit-testable object.

    from helios_worker.testing import fake_context

    ctx = fake_context(granted={"file.read"}, files={"a.cls": "public class A {}"})
    result = await Architect().analyze_apex(ctx, "a.cls")
    assert ctx.calls == [("read_file", {"path": "a.cls"})]
"""

from __future__ import annotations

from typing import Any

from helios_worker.context import WorkerContext


class FakeBridge:
    """Records everything and returns whatever the test told it to."""

    def __init__(
        self,
        *,
        files: dict[str, str] | None = None,
        answers: dict[str, Any] | None = None,
        model_reply: str = "",
        recalled: list[dict[str, Any]] | None = None,
    ) -> None:
        self.files = files or {}
        self.answers = answers or {}
        self.model_reply = model_reply
        self.recalled = recalled or []

        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.remembered: list[tuple[str, str, Any]] = []
        self.sent: list[Any] = []
        self.prompts: list[str] = []

    async def call_skill(self, name: str, **kwargs: Any) -> Any:
        self.calls.append((name, kwargs))
        if name == "read_file":
            path = kwargs["path"]
            if path not in self.files:
                raise FileNotFoundError(f"{path} is not in the fake filesystem")
            return self.files[path]
        if name == "list_directory":
            return {"entries": sorted(self.files)}
        return self.answers.get(name, {})

    async def ask_model(self, prompt: str, *, task: str, system: str | None) -> str:
        self.prompts.append(prompt)
        return self.model_reply

    async def remember(self, scope: str, key: str, value: Any) -> None:
        self.remembered.append((scope, key, value))

    async def recall(self, scope: str, query: str, limit: int) -> list[dict[str, Any]]:
        return self.recalled[:limit]

    async def send(self, message: Any) -> Any:
        self.sent.append(message)
        # Tests set answers by message kind: {"question": "sandbox"}.
        return self.answers.get(getattr(message, "kind", ""), None)


def fake_context(
    *,
    worker_id: str = "test.worker",
    granted: set[str] | None = None,
    memory: dict[str, str] | None = None,
    **bridge_kwargs: Any,
) -> WorkerContext:
    """A context wired to a FakeBridge, reachable afterwards as `ctx.bridge`.

    `granted` defaults to nothing, deliberately: the first thing an author should
    discover is which permissions their worker actually needs.
    """
    bridge = FakeBridge(**bridge_kwargs)
    ctx = WorkerContext(
        worker_id=worker_id,
        granted=granted or set(),
        memory_access=memory or {"global": "read", "project": "read", "private": "write"},
        bridge=bridge,
    )
    # Attached for assertions; not part of the real context, so a worker relying on it
    # will fail in production — which is correct.
    ctx.bridge = bridge  # type: ignore[attr-defined]
    ctx.calls = bridge.calls  # type: ignore[attr-defined]
    ctx.sent = bridge.sent  # type: ignore[attr-defined]
    return ctx
