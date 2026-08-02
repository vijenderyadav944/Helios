"""Skills are the only way Helios touches the machine, so the guards get tests.

Two things the permission engine cannot check, because it gates by capability and
knows nothing about the target: that mutations stay out of protected system folders,
and that a delete is recoverable.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from helios.config import PermissionConfig, Settings
from helios.permissions import ActionRequest, PermissionEngine
from helios.permissions.levels import Level
from helios.skills import SkillError
from helios.skills import files as file_skills
from helios.skills import registry as registry_module
from helios.skills import skill_registry as registry


@pytest.fixture(autouse=True)
def allow_everything(monkeypatch, tmp_path):
    """Run with every level auto-allowed, so tests exercise the skills' own guards."""
    from helios.permissions import audit as audit_module
    from helios.permissions import audit_log

    monkeypatch.setattr(audit_log, "path", tmp_path / "audit.jsonl")
    monkeypatch.setattr(audit_log, "_tip", audit_module.GENESIS)

    settings = Settings()
    settings.permissions = PermissionConfig(
        policy={str(i): "allow" for i in range(5)}, always_confirm=[]
    )
    permissive = PermissionEngine(settings)
    monkeypatch.setattr(registry_module, "engine", permissive)

    monkeypatch.setattr(file_skills, "TRASH", tmp_path / "trash")
    yield


async def test_write_then_read_round_trip(tmp_path):
    target = tmp_path / "notes.txt"

    written = await registry.run("write_file", {"path": str(target), "content": "hello"})
    assert written["created"] is True

    read = await registry.run("read_file", {"path": str(target)})
    assert read["content"] == "hello"


async def test_delete_is_recoverable(tmp_path):
    target = tmp_path / "important.txt"
    target.write_text("do not lose me", encoding="utf-8")

    result = await registry.run("delete_file", {"path": str(target)})

    assert not target.exists()
    assert result["recoverable"] is True
    assert Path(result["trashed"]).read_text(encoding="utf-8") == "do not lose me"


async def test_delete_can_be_undone(tmp_path, monkeypatch):
    target = tmp_path / "oops.txt"
    target.write_text("still here", encoding="utf-8")

    await registry.run("delete_file", {"path": str(target)})
    assert not target.exists()

    assert await registry_module.engine.undo_last() is not None
    assert target.read_text(encoding="utf-8") == "still here"


async def test_overwrite_can_be_undone(tmp_path):
    target = tmp_path / "config.ini"
    target.write_text("original", encoding="utf-8")

    await registry.run("write_file", {"path": str(target), "content": "replaced"})
    assert target.read_text(encoding="utf-8") == "replaced"

    await registry_module.engine.undo_last()
    assert target.read_text(encoding="utf-8") == "original"


@pytest.mark.skipif(not os.environ.get("SystemRoot"), reason="Windows only")
async def test_protected_roots_refuse_mutation():
    """A confirmation is not informed consent if the user cannot see it means System32."""
    system32 = Path(os.environ["SystemRoot"]) / "System32" / "helios-should-never-write.txt"

    with pytest.raises(SkillError, match="protected location"):
        await registry.run("write_file", {"path": str(system32), "content": "no"})

    with pytest.raises(SkillError, match="protected location"):
        await registry.run("delete_file", {"path": str(system32)})


async def test_move_refuses_to_overwrite(tmp_path):
    source = tmp_path / "a.txt"
    destination = tmp_path / "b.txt"
    source.write_text("a", encoding="utf-8")
    destination.write_text("b", encoding="utf-8")

    with pytest.raises(SkillError, match="already exists"):
        await registry.run(
            "move_file", {"source": str(source), "destination": str(destination)}
        )
    assert destination.read_text(encoding="utf-8") == "b"


async def test_missing_file_reports_clearly(tmp_path):
    with pytest.raises(SkillError, match="does not exist"):
        await registry.run("read_file", {"path": str(tmp_path / "ghost.txt")})


async def test_unknown_skill_is_refused():
    with pytest.raises(SkillError, match="no skill called"):
        await registry.run("delete_everything", {})


async def test_missing_required_argument_is_refused():
    with pytest.raises(SkillError, match="needs path"):
        await registry.run("read_file", {})


async def test_unexpected_arguments_are_dropped(tmp_path):
    """Models routinely invent an extra argument; that should not be a crash."""
    target = tmp_path / "x.txt"
    target.write_text("fine", encoding="utf-8")

    result = await registry.run(
        "read_file", {"path": str(target), "encoding": "utf-8", "mode": "r"}
    )
    assert result["content"] == "fine"


async def test_search_finds_files(tmp_path):
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "invoice-01.pdf").write_text("x", encoding="utf-8")
    (tmp_path / "notes.txt").write_text("y", encoding="utf-8")

    found = await registry.run(
        "search_files", {"directory": str(tmp_path), "pattern": "*.pdf"}
    )
    assert found["count"] == 1
    assert found["results"][0]["name"] == "invoice-01.pdf"


class TestPreapproval:
    """A plan approval covers its steps — except level 4, which always asks again."""

    @pytest.fixture
    def engine(self):
        settings = Settings()
        settings.permissions = PermissionConfig(
            policy={str(i): "prompt" for i in range(5)}, always_confirm=[3, 4]
        )
        return PermissionEngine(settings)

    async def test_preapproval_covers_high_risk(self, engine):
        decision, _ = await engine.evaluate(
            ActionRequest(
                capability="file.delete",
                actor="planner",
                summary="Delete C:/x/old.txt",
                preapproved_by="plan-123",
            )
        )
        assert decision.allowed and not decision.prompted

    @pytest.mark.parametrize(
        "capability", ["disk.format", "credential.modify", "device.remote_execute"]
    )
    async def test_preapproval_never_covers_critical(self, engine, capability):
        decision, cap = await engine.evaluate(
            ActionRequest(
                capability=capability,
                actor="planner",
                summary="something drastic",
                preapproved_by="plan-123",
            )
        )
        assert cap is not None and cap.level is Level.CRITICAL
        assert decision.prompted, f"{capability} was batched behind a plan approval"

    async def test_without_preapproval_high_risk_still_prompts(self, engine):
        decision, _ = await engine.evaluate(
            ActionRequest(capability="file.delete", actor="planner", summary="Delete x")
        )
        assert decision.prompted
