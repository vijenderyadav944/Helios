"""WorkerContext — the single door between a worker and the machine.

Every capability is a property that raises unless the worker was *granted* it. Not
unless it *asked* for it: effective permission is manifest ∩ user grant ∩ level policy,
and the intersection is computed here, once, at construction. A worker that requested
`file.write` and was refused simply has no `ctx.files.write` to call — the failure is a
missing attribute at the first attempt, not a silent no-op three steps later.

The context is created by the runtime and handed in. A worker cannot build one, which
is why it cannot widen its own access.
"""

from __future__ import annotations

from typing import Any, Awaitable, Callable, Protocol


class PermissionDenied(RuntimeError):
    """Raised when a worker reaches for something it was not granted."""


def _text_of(result: Any) -> str:
    """Pull the text out of whatever shape a skill returned."""
    if isinstance(result, str):
        return result
    if isinstance(result, dict):
        for key in ("content", "text", "body", "data"):
            value = result.get(key)
            if isinstance(value, str):
                return value
    return "" if result is None else str(result)


class CoreBridge(Protocol):
    """What the runtime must provide. Kept minimal and explicit so the SDK can be
    tested against a fake — a worker author should never need Helios running."""

    async def call_skill(self, name: str, **kwargs: Any) -> Any: ...
    async def ask_model(self, prompt: str, *, task: str, system: str | None) -> str: ...
    async def remember(self, scope: str, key: str, value: Any) -> None: ...
    async def recall(self, scope: str, query: str, limit: int) -> list[dict[str, Any]]: ...
    async def send(self, message: Any) -> Any: ...


class _Gate:
    """A namespace whose methods exist only when the matching capability was granted."""

    def __init__(self, worker_id: str, granted: set[str], bridge: CoreBridge) -> None:
        self._worker = worker_id
        self._granted = granted
        self._bridge = bridge

    def _require(self, capability: str, what: str) -> None:
        if capability not in self._granted:
            raise PermissionDenied(
                f"{self._worker} tried to {what} but was not granted '{capability}'. "
                f"Add it to worker.yaml with a reason, and the user will be asked at "
                f"install time."
            )


class Files(_Gate):
    async def read(self, path: str) -> str:
        """The file's text.

        Normalised here, deliberately. Core's skills return envelopes with metadata
        around the payload, and a worker author who writes `source.splitlines()` should
        not have to know that — nor should their worker break when the envelope gains a
        field. The SDK's job is to be a stable surface over a moving one.
        """
        self._require("file.read", f"read {path}")
        result = await self._bridge.call_skill("read_file", path=path)
        return _text_of(result)

    async def write(self, path: str, content: str) -> dict[str, Any]:
        self._require("file.write", f"write {path}")
        return await self._bridge.call_skill("write_file", path=path, content=content)

    async def list(self, path: str) -> dict[str, Any]:
        self._require("file.search", f"list {path}")
        return await self._bridge.call_skill("list_directory", path=path)


class Browser(_Gate):
    async def open(self, url: str) -> dict[str, Any]:
        self._require("browser.navigate", f"open {url}")
        return await self._bridge.call_skill("open_url", url=url)

    async def search(self, query: str) -> dict[str, Any]:
        self._require("browser.navigate", f"search for {query!r}")
        return await self._bridge.call_skill("web_search", query=query)


class Screen(_Gate):
    async def read(self) -> dict[str, Any]:
        self._require("screen.inspect", "read the screen")
        return await self._bridge.call_skill("find_elements")

    async def describe(self) -> dict[str, Any]:
        self._require("screen.read", "describe the screen")
        return await self._bridge.call_skill("describe_screen")


class Memory:
    """Three scopes, each independently permitted by the manifest.

    Private defaults to writable — a worker that cannot keep notes cannot get better at
    its job. Global defaults to read-only, because one worker rewriting what every other
    worker believes about the user is how a single bad package poisons the whole system.
    """

    def __init__(self, worker_id: str, access: dict[str, str], bridge: CoreBridge) -> None:
        self._worker = worker_id
        self._access = access
        self._bridge = bridge

    def _require(self, scope: str, need: str) -> None:
        have = self._access.get(scope, "none")
        ok = {"none": set(), "read": {"read"}, "write": {"read", "write"}}[have]
        if need not in ok:
            raise PermissionDenied(
                f"{self._worker} has '{have}' access to {scope} memory, so it cannot "
                f"{need}. Change `memory.{scope}` in worker.yaml."
            )

    async def remember(self, key: str, value: Any, *, scope: str = "private") -> None:
        self._require(scope, "write")
        await self._bridge.remember(scope, key, value)

    async def recall(self, query: str, *, scope: str = "private", limit: int = 5):
        self._require(scope, "read")
        return await self._bridge.recall(scope, query, limit)


class WorkerContext:
    """Handed to every tool and to `on_task`. The worker's whole world."""

    def __init__(
        self,
        *,
        worker_id: str,
        granted: set[str],
        memory_access: dict[str, str],
        bridge: CoreBridge,
        task: Any = None,
    ) -> None:
        self.worker_id = worker_id
        self.task = task
        self.granted = frozenset(granted)
        self._bridge = bridge

        self.files = Files(worker_id, granted, bridge)
        self.browser = Browser(worker_id, granted, bridge)
        self.screen = Screen(worker_id, granted, bridge)
        self.memory = Memory(worker_id, memory_access, bridge)

    def may(self, capability: str) -> bool:
        """For a worker that wants to offer a better path when it lacks something,
        rather than failing halfway through."""
        return capability in self.granted

    async def learn(self, subject: str, should_be: str, *, was: str = "", note: str = "") -> None:
        """Record that the user corrected this worker.

        Deliberately narrow: "you said `was` about `subject`, it is actually
        `should_be`". Free-form feedback is not accepted, because prose written into
        memory gets recalled, repeated and rewritten until a passing remark has become
        a fact the worker defends.

        Writes to private memory, so one worker's corrections never silently change
        another's behaviour.
        """
        from helios_worker.learning import Correction

        correction = Correction(subject=subject, should_be=should_be, was=was, note=note)
        await self.memory.remember(
            f"correction/{correction.key}", correction.to_json(), scope="private"
        )

    async def corrections(self, about: str = "", limit: int = 50):
        """Everything this worker has been told it got wrong."""
        from helios_worker.learning import Correction, Corrections

        hits = await self.memory.recall(f"correction {about}".strip(), scope="private",
                                        limit=limit)
        entries = []
        for hit in hits:
            raw = hit.get("value") if isinstance(hit, dict) else None
            if isinstance(raw, dict) and raw.get("subject"):
                entries.append(Correction.from_json(raw))
        return Corrections(entries)

    async def think(self, prompt: str, *, task: str = "reasoning", system: str | None = None) -> str:
        """Ask a model. Which model is Core's decision, not the worker's — that is what
        makes a worker portable across providers and what keeps private work on-device."""
        return await self._bridge.ask_model(prompt, task=task, system=system)

    async def ask(self, text: str, options: list[str] | None = None) -> str:
        """Put a question to the user and wait for the answer."""
        from helios_worker.messages import Question

        return await self._bridge.send(Question(text=text, options=options or []))

    async def delegate(self, to: str, goal: str, **inputs: Any) -> Any:
        """Hand a sub-goal to another worker, by id or by capability."""
        from helios_worker.messages import Delegation

        return await self._bridge.send(Delegation(to=to, goal=goal, inputs=inputs))

    async def notify(self, text: str, level: str = "info") -> None:
        from helios_worker.messages import Notification

        await self._bridge.send(Notification(text=text, level=level))  # type: ignore[arg-type]

    async def request_permission(self, capability: str, reason: str, summary: str) -> bool:
        """The only route to doing something not already granted."""
        from helios_worker.messages import ApprovalRequest

        return bool(await self._bridge.send(
            ApprovalRequest(capability=capability, reason=reason, summary=summary)
        ))
