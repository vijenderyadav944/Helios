"""Obsidian vault as Helios's long-term memory.

Memory is stored as plain markdown notes with YAML frontmatter, in a folder you own.
That choice does real work:

  - You can read, edit and delete what Helios remembers, in Obsidian or any text
    editor, without Helios running and without trusting it to render its own memory
    honestly. Editing a note there changes what Helios knows.
  - `[[wikilinks]]` in the body *are* the knowledge graph. No separate graph database
    to drift out of sync with what you can see.
  - If you stop using Helios, your memory is still a folder of markdown. Nothing is
    trapped in a proprietary store.

Obsidian itself is optional — a vault is just a directory. Helios adopts an existing
one if you have it and creates a plain folder if you don't.
"""

from __future__ import annotations

import json
import logging
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

log = logging.getLogger(__name__)

NoteType = Literal[
    "conversation", "project", "person", "device", "preference", "fact", "index"
]

# Notes live under one folder so Helios never scatters files through your own notes.
ROOT_FOLDER = "Helios"

FOLDERS: dict[str, str] = {
    "conversation": "Conversations",
    "project": "Projects",
    "person": "People",
    "device": "Devices",
    "preference": "Preferences",
    "fact": "Facts",
    "index": "",
}

WIKILINK = re.compile(r"\[\[([^\]|#]+)(?:[|#][^\]]*)?\]\]")
FRONTMATTER = re.compile(r"\A---\r?\n(.*?)\r?\n---\r?\n?", re.DOTALL)


@dataclass(slots=True)
class Note:
    id: str
    title: str
    type: NoteType
    body: str
    path: Path
    created: str
    updated: str
    privacy: str = "normal"  # normal | private — private never leaves the machine
    tags: list[str] = field(default_factory=list)
    links: list[str] = field(default_factory=list)
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def is_private(self) -> bool:
        return self.privacy == "private"

    def to_json(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "type": self.type,
            "body": self.body,
            "path": str(self.path),
            "created": self.created,
            "updated": self.updated,
            "privacy": self.privacy,
            "tags": self.tags,
            "links": self.links,
        }


class Vault:
    """Reads and writes an Obsidian-compatible markdown vault."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root).expanduser().resolve()
        self.helios = self.root / ROOT_FOLDER

    # ---- setup ------------------------------------------------------------

    def ensure(self) -> None:
        """Create the vault skeleton. Safe to call on an existing vault."""
        self.helios.mkdir(parents=True, exist_ok=True)
        for folder in FOLDERS.values():
            if folder:
                (self.helios / folder).mkdir(exist_ok=True)

        # Mark it as an Obsidian vault so the app opens it directly, but never
        # overwrite settings in a vault the user already had.
        obsidian = self.root / ".obsidian"
        if not obsidian.exists():
            obsidian.mkdir(parents=True, exist_ok=True)
            (obsidian / "app.json").write_text("{}", encoding="utf-8")

        index = self.helios / "Helios.md"
        if not index.exists():
            self.write(
                Note(
                    id="index",
                    title="Helios",
                    type="index",
                    body=(
                        "Everything Helios remembers lives in this folder, as markdown "
                        "you can read and edit.\n\n"
                        "Edit a note here and Helios picks up the change. Delete one and "
                        "it forgets. Set `privacy: private` in a note's frontmatter and "
                        "its contents will never be sent to a cloud provider.\n\n"
                        "## Sections\n\n"
                        "- [[Conversations]] — what was said, by day\n"
                        "- [[Projects]] — what you are working on\n"
                        "- [[People]] — who you work with\n"
                        "- [[Devices]] — machines Helios knows about\n"
                        "- [[Preferences]] — how you like things done\n"
                        "- [[Facts]] — everything else worth keeping\n"
                    ),
                    path=index,
                    created=_now(),
                    updated=_now(),
                )
            )

    @classmethod
    def resolve(cls, configured: str | None) -> Vault:
        """Pick a vault: the configured one, an existing Obsidian vault, or a new one."""
        if configured:
            return cls(Path(configured))

        detected = detect_obsidian_vault()
        if detected:
            log.info("adopting existing Obsidian vault at %s", detected)
            return cls(detected)

        return cls(default_vault_path())

    # ---- paths ------------------------------------------------------------

    def folder_for(self, note_type: NoteType) -> Path:
        folder = FOLDERS.get(note_type, "Facts")
        return self.helios / folder if folder else self.helios

    def path_for(self, note_type: NoteType, title: str) -> Path:
        return self.folder_for(note_type) / f"{safe_filename(title)}.md"

    # ---- read -------------------------------------------------------------

    def read(self, path: Path) -> Note | None:
        try:
            raw = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            log.warning("could not read note %s", path)
            return None

        meta, body = split_frontmatter(raw)
        # `render` writes the title back as an H1, so it has to come off on the way in
        # or every read/write round-trip stacks another heading on the note.
        body, heading = strip_leading_heading(body)
        title = str(meta.get("title") or heading or path.stem)
        note_type = str(meta.get("helios-type") or infer_type(path))
        stat = path.stat()

        return Note(
            id=str(meta.get("helios-id") or stable_id(path)),
            title=title,
            type=note_type,  # type: ignore[arg-type]
            body=body.strip(),
            path=path,
            created=str(meta.get("created") or _iso(stat.st_ctime)),
            updated=str(meta.get("updated") or _iso(stat.st_mtime)),
            privacy=str(meta.get("privacy") or "normal"),
            tags=_as_list(meta.get("tags")),
            links=sorted({m.group(1).strip() for m in WIKILINK.finditer(body)}),
            extra={
                k: v
                for k, v in meta.items()
                if k
                not in {"helios-id", "helios-type", "title", "created", "updated", "privacy", "tags"}
            },
        )

    def all_notes(self) -> list[Note]:
        if not self.helios.exists():
            return []
        notes = []
        for path in sorted(self.helios.rglob("*.md")):
            note = self.read(path)
            if note:
                notes.append(note)
        return notes

    def find(self, title: str, note_type: NoteType) -> Note | None:
        path = self.path_for(note_type, title)
        return self.read(path) if path.exists() else None

    # ---- write ------------------------------------------------------------

    def write(self, note: Note) -> Note:
        note.path.parent.mkdir(parents=True, exist_ok=True)
        note.updated = _now()
        note.links = sorted({m.group(1).strip() for m in WIKILINK.finditer(note.body)})
        note.path.write_text(render(note), encoding="utf-8")
        return note

    def upsert(
        self,
        *,
        title: str,
        body: str,
        note_type: NoteType = "fact",
        privacy: str = "normal",
        tags: list[str] | None = None,
        append: bool = False,
    ) -> Note:
        path = self.path_for(note_type, title)
        existing = self.read(path) if path.exists() else None

        if existing:
            # Never silently discard something the user may have written by hand.
            existing.body = f"{existing.body}\n\n{body}".strip() if append else body
            existing.privacy = privacy
            if tags:
                existing.tags = sorted(set(existing.tags) | set(tags))
            return self.write(existing)

        return self.write(
            Note(
                id=stable_id(path),
                title=title,
                type=note_type,
                body=body.strip(),
                path=path,
                created=_now(),
                updated=_now(),
                privacy=privacy,
                tags=sorted(set(tags or []) | {"helios"}),
            )
        )

    def append_conversation(self, role: str, text: str, when: float | None = None) -> Note:
        """Conversations accumulate into one note per day, like a journal."""
        stamp = datetime.fromtimestamp(when) if when else datetime.now()
        title = stamp.strftime("%Y-%m-%d")
        speaker = "You" if role == "user" else "Helios"
        entry = f"**{stamp.strftime('%H:%M')} · {speaker}**\n\n{text.strip()}"
        return self.upsert(
            title=title,
            body=entry,
            note_type="conversation",
            tags=["conversation"],
            append=True,
        )

    def delete(self, note_id: str) -> bool:
        for note in self.all_notes():
            if note.id == note_id:
                note.path.unlink(missing_ok=True)
                return True
        return False

    # ---- introspection ----------------------------------------------------

    def stats(self) -> dict[str, Any]:
        notes = self.all_notes()
        by_type: dict[str, int] = {}
        for note in notes:
            by_type[note.type] = by_type.get(note.type, 0) + 1
        return {
            "root": str(self.root),
            "folder": str(self.helios),
            "exists": self.helios.exists(),
            "notes": len(notes),
            "private": sum(1 for n in notes if n.is_private),
            "links": sum(len(n.links) for n in notes),
            "byType": by_type,
        }


# --------------------------------------------------------------------------


def render(note: Note) -> str:
    """Note -> markdown. Frontmatter keys are ordered so diffs stay readable."""
    meta: dict[str, Any] = {
        "helios-id": note.id,
        "helios-type": note.type,
        "created": note.created,
        "updated": note.updated,
        "privacy": note.privacy,
    }
    meta.update(note.extra)
    if note.tags:
        meta["tags"] = note.tags

    lines = ["---"]
    for key, value in meta.items():
        lines.append(f"{key}: {_yaml_value(value)}")
    lines.append("---")
    lines.append("")
    lines.append(f"# {note.title}")
    lines.append("")
    lines.append(note.body.strip())
    lines.append("")
    return "\n".join(lines)


def strip_leading_heading(body: str) -> tuple[str, str | None]:
    """Remove a leading `# Heading`, returning the rest of the body and the heading."""
    stripped = body.lstrip("\n")
    if not stripped.startswith("# "):
        return body.strip(), None
    first, _, rest = stripped.partition("\n")
    return rest.strip(), first[2:].strip() or None


def split_frontmatter(raw: str) -> tuple[dict[str, Any], str]:
    match = FRONTMATTER.match(raw)
    if not match:
        return {}, raw
    return parse_frontmatter(match.group(1)), raw[match.end() :]


def parse_frontmatter(block: str) -> dict[str, Any]:
    """Parse the YAML subset Obsidian frontmatter actually uses.

    PyYAML would be stricter, but a user's hand-edited frontmatter should never be
    able to stop Helios reading the note body — so unparseable lines are skipped
    rather than raising.
    """
    meta: dict[str, Any] = {}
    key: str | None = None

    for line in block.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue

        # A "- item" line continues the previous key as a list.
        if line.lstrip().startswith("- ") and key:
            meta.setdefault(key, [])
            if isinstance(meta[key], list):
                meta[key].append(_scalar(line.lstrip()[2:]))
            continue

        if ":" not in line:
            continue
        raw_key, _, raw_value = line.partition(":")
        key = raw_key.strip()
        value = raw_value.strip()

        if not value:
            meta[key] = []
        elif value.startswith("[") and value.endswith("]"):
            meta[key] = [_scalar(v) for v in value[1:-1].split(",") if v.strip()]
        else:
            meta[key] = _scalar(value)

    return meta


def _scalar(value: str) -> Any:
    value = value.strip().strip('"').strip("'")
    if value.lower() in {"true", "false"}:
        return value.lower() == "true"
    return value


def _yaml_value(value: Any) -> str:
    if isinstance(value, list):
        return "[" + ", ".join(str(v) for v in value) + "]"
    if isinstance(value, bool):
        return "true" if value else "false"
    text = str(value)
    return json.dumps(text) if any(c in text for c in ":#[]{}") else text


def _as_list(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(v) for v in value]
    if isinstance(value, str) and value:
        return [v.strip() for v in value.split(",") if v.strip()]
    return []


def safe_filename(title: str) -> str:
    """Obsidian-safe filename. Keeps spaces and unicode; strips what the OS rejects."""
    cleaned = unicodedata.normalize("NFC", title)
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", cleaned).strip(". ")
    return (cleaned or "Untitled")[:120]


def stable_id(path: Path) -> str:
    import hashlib

    return hashlib.sha256(str(path).encode("utf-8")).hexdigest()[:12]


def infer_type(path: Path) -> str:
    parent = path.parent.name
    for note_type, folder in FOLDERS.items():
        if folder and folder == parent:
            return note_type
    return "fact"


def default_vault_path() -> Path:
    """Where to put a new vault.

    Deliberately not the app data folder. This is a folder the user is meant to open,
    read and edit — burying their AI's memory somewhere they would never navigate to
    would undercut the whole reason for storing it as markdown.
    """
    documents = Path.home() / "Documents"
    return (documents if documents.is_dir() else Path.home()) / "Helios Vault"


def detect_obsidian_vault() -> Path | None:
    """Read Obsidian's own vault registry, so Helios lands in the vault you use."""
    import os
    import sys

    if sys.platform == "win32":
        config = Path(os.environ.get("APPDATA", "")) / "obsidian" / "obsidian.json"
    elif sys.platform == "darwin":
        config = Path.home() / "Library" / "Application Support" / "obsidian" / "obsidian.json"
    else:
        config = Path.home() / ".config" / "obsidian" / "obsidian.json"

    if not config.exists():
        return None
    try:
        vaults = json.loads(config.read_text(encoding="utf-8")).get("vaults", {})
    except (OSError, json.JSONDecodeError):
        return None

    # Prefer the one Obsidian opened most recently.
    candidates = [
        (v.get("ts", 0), Path(v["path"]))
        for v in vaults.values()
        if v.get("path") and Path(v["path"]).exists()
    ]
    if not candidates:
        return None
    return max(candidates)[1]


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _iso(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp).isoformat(timespec="seconds")
