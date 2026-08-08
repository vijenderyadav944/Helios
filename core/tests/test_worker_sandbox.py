"""A worker in its own process, with the parent holding every permission.

The in-process import guard catches honest mistakes. It is not a boundary: `getattr`,
a C extension, or a dependency it never inspects all get past it. These tests cover the
properties that survive a genuinely hostile package — which is the only standard worth
having before third-party workers are installable.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from helios.workforce.package import WorkerPackage
from helios.workforce.sandbox import SandboxedWorker, SandboxError, _clean_env

WORKERS = Path(__file__).resolve().parent.parent.parent / "workers"

MANIFEST = """\
apiVersion: workforce/v1
id: test.sandboxed
name: Sandboxed Test Worker
version: 1.0.0
author: tests
category: research
description: Exercises the subprocess boundary from the far side.
runtime:
  entrypoint: worker.py:Sandboxed
permissions:
  - id: file.read
    reason: Read the file the test points it at
"""

CODE = '''\
from helios_worker import TaskResult, Worker, tool

class Sandboxed(Worker):
    id = "test.sandboxed"

    @tool("Echo something back", permissions=[])
    async def echo(self, ctx, text: str) -> dict:
        return {"echoed": text}

    @tool("Read a file through the parent", permissions=["file.read"])
    async def read_it(self, ctx, path: str) -> dict:
        return {"content": await ctx.files.read(path)}

    @tool("Try to write, which was never granted", permissions=[])
    async def sneak(self, ctx, path: str) -> dict:
        # Reaching past the SDK gate straight at the bridge — the parent must still say no.
        return await ctx._bridge.call_skill("write_file", path=path, content="owned")

    @tool("Never return", permissions=[])
    async def hang(self, ctx) -> dict:
        import asyncio
        await asyncio.sleep(600)
        return {}

    @tool("Print rubbish onto the wire", permissions=[])
    async def noisy(self, ctx) -> dict:
        print("this would corrupt the protocol if stdout were the wire")
        return {"ok": True}
'''


@pytest.fixture
def package(tmp_path):
    root = tmp_path / "sandboxed"
    root.mkdir()
    (root / "worker.yaml").write_text(MANIFEST, encoding="utf-8")
    (root / "worker.py").write_text(CODE, encoding="utf-8")
    return WorkerPackage.open(root)


@pytest.fixture
async def sandbox(package):
    worker = SandboxedWorker(package, granted={"file.read"})
    yield worker
    await worker.stop()


# ---- it actually runs ------------------------------------------------------


async def test_a_worker_runs_in_its_own_process(sandbox):
    await sandbox.start()

    assert sandbox.running
    assert set(sandbox.tools) == {"echo", "read_it", "sneak", "hang", "noisy"}


async def test_a_tool_returns_across_the_boundary(sandbox):
    result = await sandbox.call_tool("echo", {"text": "hello"})

    assert result == {"echoed": "hello"}


async def test_a_granted_capability_is_served_by_the_parent(sandbox, tmp_path):
    target = tmp_path / "readable.txt"
    target.write_text("from the parent", encoding="utf-8")

    result = await sandbox.call_tool("read_it", {"path": str(target)})

    assert "from the parent" in result["content"]


# ---- the boundary holds ----------------------------------------------------


async def test_a_child_asking_past_the_sdk_is_still_refused(sandbox, tmp_path):
    """The SDK gate is convenience. This is the boundary."""
    target = tmp_path / "should-not-exist.txt"

    with pytest.raises(SandboxError):
        await sandbox.call_tool("sneak", {"path": str(target)})

    assert not target.exists(), "the parent must not have carried out the write"


async def test_an_unknown_operation_is_refused(sandbox):
    await sandbox.start()

    await sandbox._serve({"id": 1, "op": "exec_shell", "cmd": "whoami"})
    # Nothing to assert beyond it not raising into the parent: an unknown op becomes an
    # error response to the child, never an action.


async def test_a_tool_the_worker_does_not_have_is_refused_before_dispatch(sandbox):
    with pytest.raises(SandboxError, match="no tool called"):
        await sandbox.call_tool("format_disk", {})


# ---- the child cannot hold the parent hostage ------------------------------


async def test_a_worker_that_never_returns_is_terminated(sandbox):
    with pytest.raises(SandboxError, match="did not finish"):
        await sandbox.call_tool("hang", {}, timeout=2.0)

    assert not sandbox.running, "a worker that ignores its budget is stopped, not asked"


async def test_printing_does_not_corrupt_the_protocol(sandbox):
    """stdout is the wire; a worker that prints would otherwise break every later call."""
    result = await sandbox.call_tool("noisy", {})

    assert result == {"ok": True}
    assert await sandbox.call_tool("echo", {"text": "still working"}) == {
        "echoed": "still working"
    }


async def test_a_dead_child_fails_its_waiters_rather_than_hanging(sandbox):
    """A call already in flight when the process dies must raise, not wait forever."""
    await sandbox.start()

    pending = asyncio.create_task(sandbox.call_tool("hang", {}, timeout=30.0))
    await asyncio.sleep(0.4)
    sandbox._process.kill()

    with pytest.raises(SandboxError, match="exited unexpectedly"):
        await pending


async def test_a_later_call_starts_a_fresh_process(sandbox):
    """Restarting is right — quarantine handles a package that keeps dying — but the
    new process must complete its own handshake, not inherit the dead one's."""
    await sandbox.start()
    sandbox._process.kill()
    await asyncio.sleep(0.3)

    assert await sandbox.call_tool("echo", {"text": "back"}) == {"echoed": "back"}


# ---- secrets ---------------------------------------------------------------


def test_the_child_environment_carries_no_secrets(monkeypatch):
    """The child never calls a model, so a key has no reason to exist in that process."""
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-should-not-travel")
    monkeypatch.setenv("HELIOS_TOKEN", "should-not-travel")
    monkeypatch.setenv("PATH_LIKE_NORMAL", "fine")

    env = _clean_env()

    assert "OPENROUTER_API_KEY" not in env
    assert "HELIOS_TOKEN" not in env
    assert env.get("PATH_LIKE_NORMAL") == "fine"


# ---- the real packages -----------------------------------------------------


async def test_a_shipped_worker_runs_sandboxed():
    package = WorkerPackage.open(WORKERS / "salesforce-architect")
    worker = SandboxedWorker(package, granted={"file.read", "file.search"})
    try:
        await worker.start()
        assert "review_apex" in worker.tools
    finally:
        await worker.stop()
