"""The SDK's job is to make the permission boundary unavoidable.

A worker should not be able to reach the machine except through a granted capability,
and the failure when it tries should be immediate and legible — not a silent no-op that
surfaces three steps later as a wrong answer.
"""

from __future__ import annotations

import pytest

from helios_worker import Question, TaskRequest, TaskResult, Worker, tool
from helios_worker.context import PermissionDenied
from helios_worker.testing import fake_context


class Architect(Worker):
    id = "salesforce.architect"

    @tool("Analyse an Apex class for governor-limit risk", permissions=["file.read"])
    async def analyze_apex(self, ctx, path: str) -> dict:
        source = await ctx.files.read(path)
        risky = [ln for ln in source.splitlines() if "SOQL" in ln and "for" in ln]
        await ctx.memory.remember(f"apex-risk:{path}", len(risky))
        return {"path": path, "queriesInLoops": len(risky)}

    @tool("Write generated SOQL back to the project", permissions=["file.write"])
    async def save_soql(self, ctx, path: str, query: str) -> dict:
        return await ctx.files.write(path, query)

    async def on_task(self, ctx, task):
        if not task.get("org"):
            return Question("Which org — sandbox or production?")
        return TaskResult(summary="inspected", data={"org": task.get("org")})


# ---- tools are discovered, not registered ---------------------------------


def test_tools_are_found_by_inspection():
    tools = Architect.tools()

    assert set(tools) == {"analyze_apex", "save_soql"}
    assert tools["analyze_apex"]["permissions"] == ("file.read",)


def test_the_parameter_schema_comes_from_the_signature():
    """Declared separately, a schema drifts from the code. Derived, it cannot."""
    schema = Architect.tools()["save_soql"]["parameters"]

    assert schema["properties"]["path"]["type"] == "string"
    assert set(schema["required"]) == {"path", "query"}
    assert "ctx" not in schema["properties"], "ctx is the runtime's, not the model's"


def test_required_permissions_are_the_union_of_the_tools():
    assert Architect.required_permissions() == {"file.read", "file.write"}


def test_a_sync_tool_is_refused_at_definition():
    with pytest.raises(TypeError, match="must be async"):
        class Bad(Worker):
            @tool("nope")
            def sync_tool(self, ctx):  # type: ignore[misc]
                return None


def test_a_tool_without_ctx_is_refused():
    with pytest.raises(TypeError, match="must take"):
        class Bad(Worker):
            @tool("nope")
            async def no_ctx(self, path: str):
                return path


# ---- the boundary ----------------------------------------------------------


async def test_a_granted_tool_reaches_the_machine():
    ctx = fake_context(granted={"file.read"}, files={"A.cls": "for (x) { SOQL }"})

    result = await Architect().analyze_apex(ctx, "A.cls")

    assert result["queriesInLoops"] == 1
    assert ctx.calls == [("read_file", {"path": "A.cls"})]


async def test_an_ungranted_tool_fails_immediately_and_says_why():
    ctx = fake_context(granted={"file.read"})

    with pytest.raises(PermissionDenied) as exc:
        await Architect().save_soql(ctx, "out.soql", "SELECT Id FROM Account")

    message = str(exc.value)
    assert "file.write" in message
    assert "worker.yaml" in message, "the error has to say how to fix it"
    assert ctx.calls == [], "nothing may reach the machine before the check"


async def test_read_returns_text_whatever_shape_the_skill_used():
    """Found by running it: `read_file` returns an envelope, and a worker doing
    `source.splitlines()` got a dict. The SDK promises str, so it must deliver str —
    and must keep delivering it when the envelope gains a field."""
    from helios_worker.context import _text_of

    assert _text_of("plain") == "plain"
    assert _text_of({"path": "a.txt", "content": "inside"}) == "inside"
    assert _text_of({"text": "inside"}) == "inside"
    assert _text_of(None) == ""


async def test_asking_for_a_permission_is_not_having_it():
    """The intersection is manifest AND grant. Declaring is not enough."""
    ctx = fake_context(granted=set())

    with pytest.raises(PermissionDenied):
        await ctx.files.read("anything")


def test_may_lets_a_worker_offer_a_better_path():
    ctx = fake_context(granted={"file.read"})

    assert ctx.may("file.read")
    assert not ctx.may("file.write")


# ---- memory scopes ---------------------------------------------------------


async def test_private_memory_is_writable_by_default():
    """A worker that cannot keep notes cannot get better at its job."""
    ctx = fake_context(granted={"file.read"}, files={"A.cls": ""})

    await Architect().analyze_apex(ctx, "A.cls")

    assert ctx.bridge.remembered == [("private", "apex-risk:A.cls", 0)]


async def test_global_memory_is_not_writable_by_default():
    """One worker rewriting what every worker believes is how a package poisons all."""
    ctx = fake_context()

    with pytest.raises(PermissionDenied, match="global"):
        await ctx.memory.remember("user.name", "x", scope="global")


async def test_a_scope_set_to_none_cannot_even_be_read():
    ctx = fake_context(memory={"global": "none", "project": "read", "private": "write"})

    with pytest.raises(PermissionDenied):
        await ctx.memory.recall("anything", scope="global")


# ---- outcomes --------------------------------------------------------------


async def test_a_worker_asks_rather_than_guessing():
    ctx = fake_context()

    outcome = await Architect().on_task(ctx, TaskRequest(goal="check the org"))

    assert isinstance(outcome, Question)
    assert "sandbox or production" in outcome.text


async def test_a_task_tree_roots_itself():
    task = TaskRequest(goal="anything")
    assert task.root_id == task.task_id

    child = TaskRequest(goal="sub", root_id=task.root_id, parent_id=task.task_id)
    assert child.root_id == task.root_id
    assert child.task_id != task.task_id


async def test_delegation_goes_through_core_not_to_the_worker():
    ctx = fake_context()

    await ctx.delegate("research.analyst", "find the governor limits")

    assert len(ctx.sent) == 1
    assert ctx.sent[0].to == "research.analyst"
    assert ctx.sent[0].kind == "delegation"
