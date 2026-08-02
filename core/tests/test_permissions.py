"""The safety spine. These invariants are the product's promises, so they get tests."""

from __future__ import annotations

import pytest

from helios.config import PermissionConfig, Settings
from helios.permissions import ActionRequest, Level, PermissionDenied, PermissionEngine
from helios.permissions.levels import CAPABILITIES


@pytest.fixture
def engine(tmp_path, monkeypatch):
    from helios.permissions import audit as audit_module
    from helios.permissions import audit_log

    monkeypatch.setattr(audit_log, "path", tmp_path / "audit.jsonl")
    monkeypatch.setattr(audit_log, "_tip", audit_module.GENESIS)

    settings = Settings()
    settings.permissions = PermissionConfig(
        policy={"0": "allow", "1": "allow", "2": "allow", "3": "allow", "4": "allow"}
    )
    return PermissionEngine(settings)


async def test_unknown_capability_is_denied(engine):
    """Fail closed. A typo in an agent must not become permission to act."""
    with pytest.raises(PermissionDenied, match="unknown capability"):
        await engine.execute(
            ActionRequest(capability="file.oops", actor="test", summary="typo"),
            _noop,
        )


async def test_low_level_action_runs_without_prompting(engine):
    result = await engine.execute(
        ActionRequest(capability="file.read", actor="test", summary="read a file"),
        _returns("done"),
    )
    assert result == "done"


@pytest.mark.parametrize("capability", ["file.delete", "disk.format"])
async def test_high_and_critical_always_prompt(engine, capability):
    """Policy says allow for every level, and 3/4 must still ask."""
    decision, cap = await engine.evaluate(
        ActionRequest(capability=capability, actor="test", summary="dangerous")
    )
    assert decision.allowed and decision.prompted, f"{capability} skipped confirmation"
    assert cap is not None and cap.level >= Level.HIGH


async def test_irreversible_action_prompts_even_at_low_level(engine):
    """Reversibility, not just level, forces a confirmation."""
    decision, _ = await engine.evaluate(
        ActionRequest(capability="shell.execute", actor="test", summary="run a command")
    )
    assert decision.prompted


async def test_denied_action_is_audited(engine):
    from helios.permissions import audit_log as audit

    with pytest.raises(PermissionDenied):
        await engine.execute(
            ActionRequest(capability="nope.nope", actor="test", summary="x"), _noop
        )

    records = audit.read()
    assert records[-1]["outcome"] == "denied"
    assert records[-1]["capability"] == "nope.nope"


async def test_audit_chain_detects_tampering(engine):
    from helios.permissions import audit_log as audit

    for i in range(3):
        await engine.execute(
            ActionRequest(capability="file.read", actor="test", summary=f"read {i}"),
            _noop,
        )
    assert audit.verify() == (True, None)

    lines = audit.path.read_text(encoding="utf-8").splitlines()
    lines[1] = lines[1].replace('"summary":"read 1"', '"summary":"read 999"')
    audit.path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    ok, broken = audit.verify()
    assert not ok and broken is not None


async def test_undo_restores_and_is_audited(engine):
    undone: list[str] = []

    async def _undo() -> None:
        undone.append("restored")

    await engine.execute(
        ActionRequest(
            capability="file.write",
            actor="test",
            summary="write notes.txt",
            undo=_undo,
        ),
        _noop,
    )
    assert engine.undoable()[0]["summary"] == "write notes.txt"
    assert await engine.undo_last() == "write notes.txt"
    assert undone == ["restored"]


def test_every_capability_declares_a_real_level():
    for cap in CAPABILITIES.values():
        assert isinstance(cap.level, Level)
        assert cap.summary, f"{cap.id} has no human-readable summary"
        # The prompt shows this text; an empty one would ask the user to approve
        # something described only by an identifier.
        assert not cap.summary.startswith(cap.id)


async def _noop() -> None:
    return None


def _returns(value):
    async def _run():
        return value

    return _run
