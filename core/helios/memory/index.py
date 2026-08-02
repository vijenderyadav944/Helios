"""Search index over the vault.

The vault is the source of truth; this is a derived cache that can be deleted and
rebuilt at any time. That ordering matters — it is what lets you edit a note in
Obsidian and have Helios simply agree with you on the next scan, rather than the two
fighting over which copy is correct.

Keyword search is SQLite FTS5. Semantic search is optional and only fills in when an
embedding provider is connected; without one, keyword search still works.
"""

from __future__ import annotations

import array
import logging
import math
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from helios.config import data_dir
from helios.memory.vault import Note, Vault

log = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS notes (
    id        TEXT PRIMARY KEY,
    title     TEXT NOT NULL,
    type      TEXT NOT NULL,
    path      TEXT NOT NULL UNIQUE,
    privacy   TEXT NOT NULL DEFAULT 'normal',
    created   TEXT,
    updated   TEXT,
    mtime     REAL,
    tags      TEXT
);

CREATE TABLE IF NOT EXISTS links (
    source TEXT NOT NULL,
    target TEXT NOT NULL,
    PRIMARY KEY (source, target)
);
CREATE INDEX IF NOT EXISTS links_target ON links(target);

CREATE TABLE IF NOT EXISTS vectors (
    id        TEXT PRIMARY KEY,
    dim       INTEGER NOT NULL,
    embedding BLOB NOT NULL,
    model     TEXT
);

CREATE VIRTUAL TABLE IF NOT EXISTS notes_fts USING fts5(
    id UNINDEXED,
    title,
    body,
    tokenize = 'porter unicode61'
);
"""


@dataclass(slots=True)
class Hit:
    id: str
    title: str
    type: str
    path: str
    privacy: str
    snippet: str
    score: float
    via: str  # keyword | semantic

    def to_json(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "type": self.type,
            "path": self.path,
            "privacy": self.privacy,
            "snippet": self.snippet,
            "score": round(self.score, 4),
            "via": self.via,
        }


class MemoryIndex:
    def __init__(self, vault: Vault, path: Path | None = None) -> None:
        self.vault = vault
        self.path = path or (data_dir() / "memory.db")
        self.db = sqlite3.connect(self.path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)
        self.db.commit()

    def close(self) -> None:
        self.db.close()

    # ---- indexing ---------------------------------------------------------

    def sync(self) -> dict[str, int]:
        """Reconcile the index with the vault. Cheap enough to run on a timer."""
        notes = self.vault.all_notes()
        seen: set[str] = set()
        added = updated = 0

        known = {
            row["path"]: (row["id"], row["mtime"])
            for row in self.db.execute("SELECT id, path, mtime FROM notes")
        }

        for note in notes:
            seen.add(note.id)
            key = str(note.path)
            try:
                mtime = note.path.stat().st_mtime
            except OSError:
                continue

            prior = known.get(key)
            if prior and prior[1] is not None and abs(prior[1] - mtime) < 1e-6:
                continue

            self._write(note, mtime)
            if prior:
                updated += 1
            else:
                added += 1

        removed = 0
        for row in self.db.execute("SELECT id, path FROM notes"):
            if not Path(row["path"]).exists():
                self._forget(row["id"])
                removed += 1

        self.db.commit()
        if added or updated or removed:
            log.info("memory index: +%d ~%d -%d", added, updated, removed)
        return {"added": added, "updated": updated, "removed": removed, "total": len(seen)}

    def _write(self, note: Note, mtime: float) -> None:
        self.db.execute(
            """INSERT INTO notes (id, title, type, path, privacy, created, updated, mtime, tags)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(id) DO UPDATE SET
                 title=excluded.title, type=excluded.type, path=excluded.path,
                 privacy=excluded.privacy, updated=excluded.updated,
                 mtime=excluded.mtime, tags=excluded.tags""",
            (
                note.id,
                note.title,
                note.type,
                str(note.path),
                note.privacy,
                note.created,
                note.updated,
                mtime,
                ",".join(note.tags),
            ),
        )

        self.db.execute("DELETE FROM notes_fts WHERE id = ?", (note.id,))
        self.db.execute(
            "INSERT INTO notes_fts (id, title, body) VALUES (?, ?, ?)",
            (note.id, note.title, note.body),
        )

        # Wikilinks are the graph. Rewritten wholesale so a removed link disappears.
        self.db.execute("DELETE FROM links WHERE source = ?", (note.id,))
        for target in note.links:
            self.db.execute(
                "INSERT OR IGNORE INTO links (source, target) VALUES (?, ?)",
                (note.id, target),
            )

        # The body changed, so any stored embedding is now stale.
        self.db.execute("DELETE FROM vectors WHERE id = ?", (note.id,))

    def _forget(self, note_id: str) -> None:
        self.db.execute("DELETE FROM notes WHERE id = ?", (note_id,))
        self.db.execute("DELETE FROM notes_fts WHERE id = ?", (note_id,))
        self.db.execute("DELETE FROM links WHERE source = ?", (note_id,))
        self.db.execute("DELETE FROM vectors WHERE id = ?", (note_id,))

    # ---- embeddings -------------------------------------------------------

    def unembedded(self, limit: int = 32) -> list[tuple[str, str, str, bool]]:
        rows = self.db.execute(
            """SELECT n.id, n.title, n.privacy, f.body
               FROM notes n JOIN notes_fts f ON f.id = n.id
               WHERE n.id NOT IN (SELECT id FROM vectors)
               LIMIT ?""",
            (limit,),
        ).fetchall()
        return [
            (r["id"], r["title"], (r["body"] or "")[:2000], r["privacy"] == "private")
            for r in rows
        ]

    def store_embedding(self, note_id: str, vector: list[float], model: str) -> None:
        blob = array.array("f", vector).tobytes()
        self.db.execute(
            """INSERT INTO vectors (id, dim, embedding, model) VALUES (?, ?, ?, ?)
               ON CONFLICT(id) DO UPDATE SET
                 dim=excluded.dim, embedding=excluded.embedding, model=excluded.model""",
            (note_id, len(vector), blob, model),
        )
        self.db.commit()

    # ---- search -----------------------------------------------------------

    def keyword(self, query: str, limit: int = 8, include_private: bool = True) -> list[Hit]:
        clause = "" if include_private else " AND n.privacy != 'private'"
        try:
            rows = self.db.execute(
                f"""SELECT n.id, n.title, n.type, n.path, n.privacy,
                           snippet(notes_fts, 2, '', '', ' … ', 18) AS snip,
                           bm25(notes_fts) AS rank
                    FROM notes_fts JOIN notes n ON n.id = notes_fts.id
                    WHERE notes_fts MATCH ?{clause}
                    ORDER BY rank LIMIT ?""",
                (_fts_query(query), limit),
            ).fetchall()
        except sqlite3.OperationalError as exc:
            log.debug("fts query rejected (%s): %s", exc, query)
            return []

        return [
            Hit(
                id=r["id"],
                title=r["title"],
                type=r["type"],
                path=r["path"],
                privacy=r["privacy"],
                snippet=(r["snip"] or "").strip(),
                # bm25 returns lower-is-better; invert so every score reads the same way.
                score=1.0 / (1.0 + max(0.0, -r["rank"])),
                via="keyword",
            )
            for r in rows
        ]

    def semantic(
        self, vector: list[float], limit: int = 8, include_private: bool = True
    ) -> list[Hit]:
        rows = self.db.execute(
            """SELECT v.id, v.embedding, v.dim, n.title, n.type, n.path, n.privacy, f.body
               FROM vectors v
               JOIN notes n ON n.id = v.id
               JOIN notes_fts f ON f.id = v.id"""
        ).fetchall()

        scored: list[Hit] = []
        for row in rows:
            if not include_private and row["privacy"] == "private":
                continue
            stored = array.array("f")
            stored.frombytes(row["embedding"])
            score = _cosine(vector, list(stored))
            if score <= 0:
                continue
            scored.append(
                Hit(
                    id=row["id"],
                    title=row["title"],
                    type=row["type"],
                    path=row["path"],
                    privacy=row["privacy"],
                    snippet=(row["body"] or "")[:180].strip(),
                    score=score,
                    via="semantic",
                )
            )

        scored.sort(key=lambda h: h.score, reverse=True)
        return scored[:limit]

    def hybrid(self, query: str, vector: list[float] | None, limit: int = 8, include_private: bool = True) -> list[Hit]:
        hits = {h.id: h for h in self.keyword(query, limit, include_private)}
        if vector:
            for hit in self.semantic(vector, limit, include_private):
                existing = hits.get(hit.id)
                if existing:
                    # Found both ways: more likely to be what was meant.
                    existing.score = max(existing.score, hit.score) + 0.15
                    existing.via = "keyword+semantic"
                else:
                    hits[hit.id] = hit
        return sorted(hits.values(), key=lambda h: h.score, reverse=True)[:limit]

    # ---- graph ------------------------------------------------------------

    def neighbours(self, title: str, limit: int = 20) -> dict[str, list[str]]:
        outbound = [
            r["target"]
            for r in self.db.execute(
                """SELECT l.target FROM links l JOIN notes n ON n.id = l.source
                   WHERE n.title = ? LIMIT ?""",
                (title, limit),
            )
        ]
        inbound = [
            r["title"]
            for r in self.db.execute(
                """SELECT n.title FROM links l JOIN notes n ON n.id = l.source
                   WHERE l.target = ? LIMIT ?""",
                (title, limit),
            )
        ]
        return {"linksTo": outbound, "linkedFrom": inbound}

    def stats(self) -> dict[str, Any]:
        count = lambda table: self.db.execute(f"SELECT COUNT(*) c FROM {table}").fetchone()["c"]  # noqa: E731
        return {
            "notes": count("notes"),
            "links": count("links"),
            "embedded": count("vectors"),
            "private": self.db.execute(
                "SELECT COUNT(*) c FROM notes WHERE privacy = 'private'"
            ).fetchone()["c"],
            "database": str(self.path),
        }


# --------------------------------------------------------------------------


def _fts_query(query: str) -> str:
    """Quote each term so user punctuation cannot become FTS5 syntax and error out."""
    terms = [t for t in query.replace('"', " ").split() if t.strip()]
    if not terms:
        return '""'
    return " OR ".join(f'"{t}"' for t in terms)


def _cosine(a: list[float], b: list[float]) -> float:
    if len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0 or nb == 0:
        return 0.0
    return dot / (na * nb)
