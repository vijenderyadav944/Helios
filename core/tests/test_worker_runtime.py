"""The runtime computes what a worker may actually do, before the worker exists.

`effective = manifest ∩ user grant ∩ level policy`, and each term earns its place:
the manifest is what the author asked for, the grant is what the user agreed to, and
the policy is what stops a stale grant outliving the rule that permitted it.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from helios.workforce.package import WorkerPackage
from helios.workforce.runtime import WorkerHandle, effective_permissions
from helios_worker.messages import TaskRequest

REAL = Path(__file__).resolve().parent.parent.parent / "workers" / "research-analyst"


@pytest.fixture
def package():
    return WorkerPackage.open(REAL)


# ---- the intersection ------------------------------------------------------


def test_granting_everything_still_only_gives_what_was_requested(package):
    """A user cannot hand a worker more than its manifest asked for."""
    granted = effective_permissions(package, {"file.write", "shell.execute", "browser.navigate"})

    assert granted == {"browser.navigate"}, "file.write and shell.execute were never requested"


def test_requesting_more_than_was_granted_gives_the_grant(package):
    granted = effective_permissions(package, {"browser.navigate"})

    assert granted == {"browser.navigate"}
    assert "memory.write" not in granted, "requested, but the user did not agree"


def test_a_stale_grant_for_a_now_critical_capability_is_dropped(package, monkeypatch):
    """If a capability is later raised to level 4, old grants must not survive it."""
    import dataclasses

    from helios.permissions.levels import CAPABILITIES, Level

    # Capability is frozen, which is right — a capability's level must not be mutable
    # at runtime. Replace the entry instead.
    raised = dataclasses.replace(CAPABILITIES["browser.navigate"], level=Level.CRITICAL)
    monkeypatch.setitem(CAPABILITIES, "browser.navigate", raised)

    granted = effective_permissions(package, {"browser.navigate", "memory.write"})

    assert "browser.navigate" not in granted


def test_an_unknown_capability_in_a_grant_is_ignored(package):
    granted = effective_permissions(package, {"browser.navigate", "made.up.capability"})

    assert granted == {"browser.navigate"}


# ---- what the model is offered ---------------------------------------------


def test_tools_the_worker_cannot_use_are_not_offered(package):
    """A model handed a tool it cannot use keeps reaching for it, and the worker
    appears to argue with itself."""
    handle = WorkerHandle(package, granted={"browser.navigate"})

    names = [s["function"]["name"] for s in handle.tool_schemas()]

    # check_source needs only browser.navigate; research_topic also needs memory.write.
    assert names == ["research.analyst::check_source"]


def test_full_grants_offer_every_tool(package):
    handle = WorkerHandle(package, granted={"browser.navigate", "memory.write"})

    names = {s["function"]["name"] for s in handle.tool_schemas()}

    assert names == {"research.analyst::research_topic", "research.analyst::check_source"}


def test_tool_names_are_namespaced_by_worker(package):
    """Two installed workers may both define `search`. Unqualified, one would shadow
    the other in the model's tool list."""
    handle = WorkerHandle(package, granted={"browser.navigate"})

    assert all(s["function"]["name"].startswith("research.analyst::")
               for s in handle.tool_schemas())


# ---- context ---------------------------------------------------------------


def test_the_context_carries_the_effective_grant_not_the_request(package):
    handle = WorkerHandle(package, granted={"browser.navigate"})

    ctx = handle.context()

    assert ctx.may("browser.navigate")
    assert not ctx.may("memory.write"), "requested in the manifest, but not granted"


def test_the_context_carries_the_manifests_memory_scopes(package):
    handle = WorkerHandle(package, granted=set())

    ctx = handle.context()

    # worker.yaml says global: read, project: write, private: write
    assert ctx.memory._access["global"] == "read"
    assert ctx.memory._access["project"] == "write"


# ---- health ----------------------------------------------------------------


async def test_repeated_failures_quarantine_the_worker(package, monkeypatch):
    handle = WorkerHandle(package, granted={"browser.navigate", "memory.write"})

    async def always_raises(ctx, task):
        raise RuntimeError("this package is broken")

    await handle.start()
    monkeypatch.setattr(handle._instance, "on_task", always_raises)

    for _ in range(3):
        with pytest.raises(RuntimeError):
            await handle.run(TaskRequest(goal="anything"))

    assert not handle.healthy
    assert "raised 3 times" in handle.quarantined_because


async def test_a_refused_permission_does_not_count_towards_quarantine(package, monkeypatch):
    """The environment saying no is not the package being broken."""
    from helios.workforce.bridge import BridgeError

    handle = WorkerHandle(package, granted={"browser.navigate"})

    async def refused(ctx, task):
        raise BridgeError("the user declined")

    await handle.start()
    monkeypatch.setattr(handle._instance, "on_task", refused)

    for _ in range(5):
        with pytest.raises(BridgeError):
            await handle.run(TaskRequest(goal="anything"))

    assert handle.healthy, "a declined permission must not disable the worker"


async def test_a_quarantined_worker_refuses_work_with_the_reason(package):
    handle = WorkerHandle(package, granted=set())
    handle.quarantine("its entrypoint throws on import")

    with pytest.raises(Exception, match="quarantined"):
        await handle.run(TaskRequest(goal="anything"))

    handle.revive()
    assert handle.healthy
