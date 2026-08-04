"""File skills.

Two protections here that the permission engine cannot provide, because it gates by
capability and knows nothing about the target:

  - **Protected roots.** Writing to or deleting inside Windows, Program Files or the
    Helios data directory is refused outright, no matter what level the user has
    allowed. A confirmation dialog is not informed consent when the user cannot tell
    that "tidy up my downloads" resolved to `C:\\Windows\\System32`.
  - **Recoverable delete.** `file.delete` moves into a Helios trash folder and
    registers an undo that puts it back. Nothing here removes bytes permanently.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import shutil
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from helios.config import data_dir
from helios.skills.registry import SkillError, skill

log = logging.getLogger(__name__)

MAX_READ_BYTES = 400_000
MAX_RESULTS = 200

# Trash lives beside the other Helios state so undo works across restarts.
TRASH = data_dir() / "trash"


def _protected_roots() -> list[Path]:
    roots = [data_dir()]
    for env in ("SystemRoot", "ProgramFiles", "ProgramFiles(x86)"):
        value = os.environ.get(env)
        if value:
            roots.append(Path(value))
    return [r.resolve() for r in roots if r.exists()]


# Stand-ins a model writes when it does not know the real value. Left alone these
# surface as "C:\Users\YourUsername\Documents does not exist", which reads like the
# folder is missing rather than like the path was never real.
_PLACEHOLDERS = re.compile(
    r"(?:^|[\\/])"
    r"(?:"
    r"path[_\-\\/]?to(?:[\\/][\w.-]+)*"    # /path/to/file.txt, path_to_thing
    r"|your[_-]?username|username|user[_-]?name|yourname|someuser|example"
    r"|<[^>\\/]+>|\{[^}\\/]+\}"            # <your-user>, {user}
    r")"
    r"(?:[\\/]|$)",
    re.I,
)


def _resolve(raw: str) -> Path:
    if not raw or not raw.strip():
        raise SkillError("no path given")

    if _PLACEHOLDERS.search(raw):
        home = Path.home()
        raise SkillError(
            f"'{raw}' is a placeholder, not a real path. This machine's home folder is "
            f"{home} — so Documents is {home / 'Documents'} and Downloads is "
            f"{home / 'Downloads'}. Use the real path, or list the parent folder first."
        )

    try:
        return Path(os.path.expandvars(raw)).expanduser().resolve()
    except (OSError, ValueError) as exc:
        raise SkillError(f"'{raw}' is not a usable path") from exc


def _guard_mutation(path: Path) -> Path:
    """Refuse to modify anything inside a protected root."""
    for root in _protected_roots():
        if path == root or root in path.parents:
            raise SkillError(
                f"refusing to modify {path} — it is inside the protected location {root}"
            )
    return path


def _require_exists(path: Path) -> Path:
    if not path.exists():
        raise SkillError(f"{path} does not exist")
    return path


# ---- read -----------------------------------------------------------------


@skill(
    name="read_file",
    capability="file.read",
    description="Read a text file's contents.",
    parameters={"path": {"type": "string", "description": "Full path to the file"}},
    required=("path",),
    summarise=lambda a: f"Read {a.get('path')}",
)
async def read_file(path: str) -> dict[str, Any]:
    target = _require_exists(_resolve(path))
    if target.is_dir():
        raise SkillError(f"{target} is a folder, not a file")

    size = target.stat().st_size

    def _read() -> str:
        with target.open("r", encoding="utf-8", errors="replace") as fh:
            return fh.read(MAX_READ_BYTES)

    content = await asyncio.to_thread(_read)
    return {
        "path": str(target),
        "size": size,
        "truncated": size > MAX_READ_BYTES,
        "content": content,
    }


@skill(
    name="search_files",
    capability="file.search",
    description=(
        "Find files by name pattern under a folder. Use this before acting on files "
        "so the paths are real rather than guessed."
    ),
    parameters={
        "directory": {"type": "string", "description": "Folder to search in"},
        "pattern": {
            "type": "string",
            "description": "Glob pattern, e.g. '*.pdf' or 'invoice*'",
        },
        "recursive": {"type": "boolean", "description": "Search subfolders too"},
    },
    required=("directory", "pattern"),
    summarise=lambda a: f"Search {a.get('directory')} for {a.get('pattern')}",
)
async def search_files(
    directory: str, pattern: str, recursive: bool = True
) -> dict[str, Any]:
    root = _require_exists(_resolve(directory))
    if not root.is_dir():
        raise SkillError(f"{root} is not a folder")

    def _search() -> list[dict[str, Any]]:
        found = []
        iterator = root.rglob(pattern) if recursive else root.glob(pattern)
        for item in iterator:
            try:
                stat = item.stat()
            except OSError:
                continue
            found.append(
                {
                    "path": str(item),
                    "name": item.name,
                    "isDir": item.is_dir(),
                    "size": stat.st_size,
                    "modified": stat.st_mtime,
                }
            )
            if len(found) >= MAX_RESULTS:
                break
        return found

    results = await asyncio.to_thread(_search)
    return {"directory": str(root), "pattern": pattern, "count": len(results), "results": results}


@skill(
    name="list_directory",
    capability="file.search",
    description="List the immediate contents of a folder.",
    parameters={"directory": {"type": "string", "description": "Folder to list"}},
    required=("directory",),
    summarise=lambda a: f"List {a.get('directory')}",
)
async def list_directory(directory: str) -> dict[str, Any]:
    root = _require_exists(_resolve(directory))
    if not root.is_dir():
        raise SkillError(f"{root} is not a folder")

    def _list() -> list[dict[str, Any]]:
        out = []
        for item in sorted(root.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
            try:
                stat = item.stat()
            except OSError:
                continue
            out.append(
                {
                    "name": item.name,
                    "path": str(item),
                    "isDir": item.is_dir(),
                    "size": stat.st_size,
                    "modified": stat.st_mtime,
                }
            )
            if len(out) >= MAX_RESULTS:
                break
        return out

    entries = await asyncio.to_thread(_list)
    return {"directory": str(root), "count": len(entries), "entries": entries}


# ---- write ----------------------------------------------------------------


def _write_undo(args: dict[str, Any], result: Any) -> Callable[[], Awaitable[None]] | None:
    """Restore the backup taken before the write, or delete a file we created."""
    if not isinstance(result, dict):
        return None
    backup = result.get("backup")
    target = result.get("path")
    created = result.get("created")

    async def _undo() -> None:
        def _run() -> None:
            if backup and Path(backup).exists():
                shutil.move(backup, target)
            elif created and target and Path(target).exists():
                Path(target).unlink()

        await asyncio.to_thread(_run)

    return _undo


@skill(
    name="write_file",
    capability="file.write",
    description="Create a file or replace its contents.",
    parameters={
        "path": {"type": "string", "description": "Full path to write"},
        "content": {"type": "string", "description": "Text to write"},
        "append": {"type": "boolean", "description": "Append instead of replacing"},
    },
    required=("path", "content"),
    summarise=lambda a: (
        f"{'Append to' if a.get('append') else 'Write'} {a.get('path')} "
        f"({len(str(a.get('content', '')))} characters)"
    ),
    undo=_write_undo,
)
async def write_file(path: str, content: str, append: bool = False) -> dict[str, Any]:
    target = _guard_mutation(_resolve(path))
    existed = target.exists()

    def _write() -> str | None:
        target.parent.mkdir(parents=True, exist_ok=True)
        backup = None
        if existed and not append:
            # Copy the old version aside so the undo entry has something to restore.
            TRASH.mkdir(parents=True, exist_ok=True)
            backup = str(TRASH / f"{int(time.time() * 1000)}-{target.name}")
            shutil.copy2(target, backup)
        with target.open("a" if append else "w", encoding="utf-8") as fh:
            fh.write(content)
        return backup

    backup = await asyncio.to_thread(_write)
    return {
        "path": str(target),
        "created": not existed,
        "bytes": len(content.encode("utf-8")),
        "backup": backup,
    }


def _move_undo(args: dict[str, Any], result: Any) -> Callable[[], Awaitable[None]] | None:
    if not isinstance(result, dict):
        return None
    source, destination = result.get("from"), result.get("to")

    async def _undo() -> None:
        await asyncio.to_thread(shutil.move, destination, source)

    return _undo


@skill(
    name="move_file",
    capability="file.move",
    description="Move or rename a file or folder.",
    parameters={
        "source": {"type": "string", "description": "Path to move"},
        "destination": {"type": "string", "description": "New full path"},
    },
    required=("source", "destination"),
    summarise=lambda a: f"Move {a.get('source')} to {a.get('destination')}",
    undo=_move_undo,
)
async def move_file(source: str, destination: str) -> dict[str, Any]:
    src = _require_exists(_guard_mutation(_resolve(source)))
    dst = _guard_mutation(_resolve(destination))

    if dst.exists():
        raise SkillError(f"{dst} already exists — move would overwrite it")

    def _move() -> None:
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dst))

    await asyncio.to_thread(_move)
    return {"from": str(src), "to": str(dst)}


def _delete_undo(args: dict[str, Any], result: Any) -> Callable[[], Awaitable[None]] | None:
    if not isinstance(result, dict):
        return None
    original, trashed = result.get("path"), result.get("trashed")

    async def _undo() -> None:
        def _run() -> None:
            if trashed and Path(trashed).exists():
                Path(original).parent.mkdir(parents=True, exist_ok=True)
                shutil.move(trashed, original)

        await asyncio.to_thread(_run)

    return _undo


@skill(
    name="delete_file",
    capability="file.delete",
    description=(
        "Move a file or folder to Helios's recoverable trash. Nothing is erased; "
        "the action can be undone."
    ),
    parameters={"path": {"type": "string", "description": "Path to delete"}},
    required=("path",),
    summarise=lambda a: f"Move {a.get('path')} to Helios trash (recoverable)",
    undo=_delete_undo,
)
async def delete_file(path: str) -> dict[str, Any]:
    # Guard before touching the filesystem: the answer to "delete this System32 file"
    # is "no", whether or not the file happens to be there.
    target = _require_exists(_guard_mutation(_resolve(path)))

    def _trash() -> str:
        TRASH.mkdir(parents=True, exist_ok=True)
        destination = TRASH / f"{int(time.time() * 1000)}-{target.name}"
        shutil.move(str(target), str(destination))
        return str(destination)

    trashed = await asyncio.to_thread(_trash)
    log.info("moved %s to trash at %s", target, trashed)
    return {"path": str(target), "trashed": trashed, "recoverable": True}
