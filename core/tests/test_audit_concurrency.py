"""The audit log has to survive more than one writer.

The daemon writes continuously; so does any CLI command that performs an action. Two
writers each trusting their own cached tip fork the chain into parallel histories
interleaved in one file, which `verify` then reports as tampering — indistinguishable
from someone actually editing the log.
"""

from __future__ import annotations

import json
import threading

import pytest

from helios.permissions.audit import GENESIS, AuditLog


@pytest.fixture
def log_path(tmp_path):
    return tmp_path / "audit.jsonl"


def _write(log: AuditLog, actor: str, count: int) -> None:
    for i in range(count):
        log.write(
            actor=actor,
            capability="system.telemetry.read",
            level=0,
            outcome="executed",
            summary=f"{actor} {i}",
        )


def test_single_writer_chain_is_intact(log_path):
    log = AuditLog(log_path)
    _write(log, "health", 25)

    assert log.verify() == (True, None)


def test_two_instances_sharing_a_file_do_not_fork(log_path):
    """Two AuditLog objects stand in for two processes writing the same file."""
    daemon = AuditLog(log_path)
    cli = AuditLog(log_path)

    for i in range(15):
        _write(daemon, "health", 1)
        _write(cli, "orchestrator", 1)

    ok, broken = daemon.verify()
    assert ok, f"chain forked at {broken} with two writers"
    assert len(daemon.read(1000)) == 30


def test_concurrent_threads_do_not_fork(log_path):
    writers = [AuditLog(log_path) for _ in range(4)]
    threads = [
        threading.Thread(target=_write, args=(log, f"actor{i}", 20))
        for i, log in enumerate(writers)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    ok, broken = writers[0].verify()
    assert ok, f"chain forked at {broken} under concurrent writers"
    assert len(writers[0].read(1000)) == 80


def test_every_record_links_to_the_one_before_it(log_path):
    log = AuditLog(log_path)
    other = AuditLog(log_path)
    _write(log, "a", 5)
    _write(other, "b", 5)
    _write(log, "a", 5)

    rows = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines()]
    previous = GENESIS
    for row in rows:
        assert row["prevHash"] == previous, "a record pointed at the wrong parent"
        previous = row["hash"]


def test_tampering_is_still_detected(log_path):
    """The fix must not make the log accept edits — that is the whole point."""
    log = AuditLog(log_path)
    _write(log, "health", 6)

    lines = log_path.read_text(encoding="utf-8").splitlines()
    lines[2] = lines[2].replace('"summary":"health 2"', '"summary":"health 999"')
    log_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    ok, broken = log.verify()
    assert not ok and broken is not None


def test_rotate_preserves_the_old_log(log_path):
    log = AuditLog(log_path)
    _write(log, "health", 4)

    archive = log.rotate()

    assert archive.exists(), "the old log must be kept, not deleted"
    assert len(archive.read_text(encoding="utf-8").splitlines()) == 4
    assert log.read() == []

    _write(log, "health", 2)
    assert log.verify() == (True, None)
