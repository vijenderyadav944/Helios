"""Append-only, hash-chained audit log.

Every permission decision and every executed action lands here before anything else
happens. Each record carries the SHA-256 of the previous record, so removing or editing
an entry after the fact breaks the chain and `verify()` reports exactly where.

This is deliberately a plain JSONL file: the user can read their own audit trail with
any text editor, without Helios running and without trusting us to render it honestly.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import sys
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import IO, Any, Iterator

from helios.config import data_dir

log = logging.getLogger(__name__)

GENESIS = "0" * 64

# Enough to contain the last line comfortably; records are a few hundred bytes.
TAIL_BYTES = 8192


@contextmanager
def _exclusive(handle: IO[str]) -> Iterator[None]:
    """An OS-level exclusive lock, so writers in different processes take turns."""
    if sys.platform == "win32":
        import msvcrt

        handle.seek(0)
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
        except OSError:
            # LK_LOCK already retried for ~10s. Writing unlocked risks a fork, but
            # losing the record entirely is worse — the gap is visible either way.
            log.warning("could not lock the audit log; appending without it")
            yield
            return
        try:
            yield
        finally:
            handle.seek(0)
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
    else:
        import fcntl

        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _tail_hash(handle: IO[str]) -> str:
    """The hash of the last record actually on disk.

    Reads only the tail rather than the whole file — this runs on every append, and the
    log grows without bound.
    """
    handle.seek(0, 2)
    size = handle.tell()
    if size == 0:
        return GENESIS

    handle.seek(max(0, size - TAIL_BYTES))
    lines = [line for line in handle.read().splitlines() if line.strip()]
    if not lines:
        return GENESIS
    try:
        return str(json.loads(lines[-1])["hash"])
    except (json.JSONDecodeError, KeyError):
        log.error("the audit log's last record is unreadable; starting a new segment")
        return GENESIS


@dataclass(slots=True)
class AuditRecord:
    id: str
    ts: float
    actor: str  # which agent
    capability: str
    level: int
    outcome: str  # allowed | denied | prompted | executed | failed | undone
    summary: str
    detail: dict[str, Any] = field(default_factory=dict)
    correlation_id: str | None = None
    prev_hash: str = GENESIS
    hash: str = ""

    def compute_hash(self) -> str:
        body = {
            "id": self.id,
            "ts": self.ts,
            "actor": self.actor,
            "capability": self.capability,
            "level": self.level,
            "outcome": self.outcome,
            "summary": self.summary,
            "detail": self.detail,
            "correlationId": self.correlation_id,
            "prevHash": self.prev_hash,
        }
        blob = json.dumps(body, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()

    def to_json(self) -> dict[str, Any]:
        d = asdict(self)
        d["correlationId"] = d.pop("correlation_id")
        d["prevHash"] = d.pop("prev_hash")
        return d


class AuditLog:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or (data_dir() / "audit.jsonl")
        self._lock = threading.Lock()
        self._tip = self._read_tip()

    def _read_tip(self, *, attempts: int = 12, pause: float = 0.05) -> str:
        if not self.path.exists():
            return GENESIS

        last = None
        for attempt in range(attempts):
            try:
                with self.path.open("r", encoding="utf-8") as fh:
                    last = None
                    for line in fh:
                        if line.strip():
                            last = line
                break
            except PermissionError:
                # Another process holds the write lock. On Windows that surfaces as a
                # bare PermissionError, and since this runs at import time it took the
                # whole CLI down whenever the daemon happened to be writing. Waiting is
                # correct: the lock is held for a single append.
                if attempt == attempts - 1:
                    log.warning(
                        "audit log busy after %.1fs — continuing without the tip",
                        attempts * pause,
                    )
                    return GENESIS
                time.sleep(pause)

        if not last:
            return GENESIS
        try:
            return json.loads(last)["hash"]
        except Exception:
            log.error("audit log tail is corrupt; starting a new chain segment")
            return GENESIS

    def write(
        self,
        *,
        actor: str,
        capability: str,
        level: int,
        outcome: str,
        summary: str,
        detail: dict[str, Any] | None = None,
        correlation_id: str | None = None,
    ) -> AuditRecord:
        """Append one record, chained to whatever is genuinely last on disk.

        The tip is re-read from the file *under an exclusive lock* rather than trusted
        from memory. More than one process legitimately writes here — the daemon and
        any CLI command that performs an action — and an in-process lock guards nothing
        against that. Two writers trusting their own cached tip fork the chain into two
        parallel histories interleaved in one file, which `verify` then reports as
        tampering. Re-reading under the lock is the only way the chain means anything.
        """
        with self._lock:  # cheap in-process guard; the file lock does the real work
            self.path.touch(exist_ok=True)
            with self.path.open("r+", encoding="utf-8") as fh:
                with _exclusive(fh):
                    record = AuditRecord(
                        id=uuid.uuid4().hex[:16],
                        ts=time.time(),
                        actor=actor,
                        capability=capability,
                        level=level,
                        outcome=outcome,
                        summary=summary,
                        detail=detail or {},
                        correlation_id=correlation_id,
                        prev_hash=_tail_hash(fh),
                    )
                    record.hash = record.compute_hash()
                    fh.seek(0, 2)
                    fh.write(json.dumps(record.to_json(), separators=(",", ":")) + "\n")
                    fh.flush()
                    os.fsync(fh.fileno())
            self._tip = record.hash
            return record

    def rotate(self) -> Path:
        """Archive the current log and start a fresh chain.

        A hash chain cannot be repaired after the fact — that is the whole point. When
        one has forked, the honest move is to set the old file aside intact, so it can
        still be read, and begin a new chain rather than pretend the break did not
        happen.
        """
        with self._lock:
            stamp = time.strftime("%Y%m%d-%H%M%S")
            archive = self.path.with_name(f"audit-{stamp}.jsonl")
            if self.path.exists():
                self.path.rename(archive)
            self.path.touch()
            self._tip = GENESIS
            return archive

    def read(self, limit: int = 200) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        with self.path.open("r", encoding="utf-8") as fh:
            lines = [ln for ln in fh if ln.strip()]
        out = []
        for line in lines[-limit:]:
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return out

    def verify(self) -> tuple[bool, str | None]:
        """Walk the chain. Returns (ok, first_broken_record_id)."""
        if not self.path.exists():
            return True, None
        prev = GENESIS
        with self.path.open("r", encoding="utf-8") as fh:
            for line in fh:
                if not line.strip():
                    continue
                try:
                    raw = json.loads(line)
                except json.JSONDecodeError:
                    return False, "unparseable-record"
                record = AuditRecord(
                    id=raw["id"],
                    ts=raw["ts"],
                    actor=raw["actor"],
                    capability=raw["capability"],
                    level=raw["level"],
                    outcome=raw["outcome"],
                    summary=raw["summary"],
                    detail=raw.get("detail", {}),
                    correlation_id=raw.get("correlationId"),
                    prev_hash=raw.get("prevHash", GENESIS),
                )
                if record.prev_hash != prev or record.compute_hash() != raw.get("hash"):
                    return False, record.id
                prev = raw["hash"]
        return True, None


audit = AuditLog()
