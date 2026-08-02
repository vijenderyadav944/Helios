"""Development skills — reading the state of code projects.

Read only. Running builds and tests goes through `run_command`, which is level 3 and
confirms, because "run the tests" and "run this arbitrary command" are the same
capability wearing different clothes.
"""

from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path
from typing import Any

from helios.skills.registry import SkillError, skill

log = logging.getLogger(__name__)

GIT_TIMEOUT = 20

# Files that identify what kind of project a folder holds.
MARKERS = {
    "package.json": "node",
    "pyproject.toml": "python",
    "requirements.txt": "python",
    "Cargo.toml": "rust",
    "go.mod": "go",
    "pom.xml": "java",
    "build.gradle": "java",
    "Gemfile": "ruby",
    "composer.json": "php",
    "CMakeLists.txt": "cmake",
    "Dockerfile": "docker",
}


def _resolve_dir(raw: str) -> Path:
    path = Path(os.path.expandvars(raw)).expanduser().resolve()
    if not path.is_dir():
        raise SkillError(f"{path} is not a folder")
    return path


async def _git(directory: Path, *args: str) -> str:
    process = await asyncio.create_subprocess_exec(
        "git", *args,
        cwd=str(directory),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        stdin=asyncio.subprocess.DEVNULL,
    )
    try:
        stdout, stderr = await asyncio.wait_for(process.communicate(), GIT_TIMEOUT)
    except TimeoutError:
        process.kill()
        await process.wait()
        raise SkillError("git did not respond") from None

    if process.returncode != 0:
        detail = stderr.decode("utf-8", errors="replace").strip()
        raise SkillError(f"git {args[0]} failed: {detail[:200]}")
    return stdout.decode("utf-8", errors="replace")


@skill(
    name="git_status",
    capability="code.inspect",
    description=(
        "Read a git repository's branch, uncommitted changes and how far ahead or "
        "behind it is. Read only."
    ),
    parameters={"directory": {"type": "string", "description": "Path to the repository"}},
    required=("directory",),
    summarise=lambda a: f"Read git status in {a.get('directory')}",
)
async def git_status(directory: str) -> dict[str, Any]:
    root = _resolve_dir(directory)
    if not (root / ".git").exists():
        raise SkillError(f"{root} is not a git repository")

    branch = (await _git(root, "rev-parse", "--abbrev-ref", "HEAD")).strip()
    porcelain = await _git(root, "status", "--porcelain")

    changed: list[dict[str, str]] = []
    for line in porcelain.splitlines():
        if len(line) > 3:
            changed.append({"state": line[:2].strip() or "?", "path": line[3:]})

    ahead = behind = 0
    try:
        counts = (await _git(root, "rev-list", "--left-right", "--count", "@{upstream}...HEAD")).split()
        if len(counts) == 2:
            behind, ahead = int(counts[0]), int(counts[1])
    except SkillError:
        pass  # no upstream configured; not an error worth failing the whole call for

    last = ""
    try:
        last = (await _git(root, "log", "-1", "--format=%h %s (%cr)")).strip()
    except SkillError:
        pass

    return {
        "repository": str(root),
        "branch": branch,
        "changedFiles": len(changed),
        "changes": changed[:40],
        "ahead": ahead,
        "behind": behind,
        "lastCommit": last,
        "clean": not changed,
    }


@skill(
    name="project_info",
    capability="code.inspect",
    description=(
        "Identify what kind of project a folder holds — language, package manager, "
        "whether it is a git repository. Read only."
    ),
    parameters={"directory": {"type": "string", "description": "Path to the project"}},
    required=("directory",),
    summarise=lambda a: f"Inspect the project at {a.get('directory')}",
)
async def project_info(directory: str) -> dict[str, Any]:
    root = _resolve_dir(directory)

    def _inspect() -> dict[str, Any]:
        kinds: list[str] = []
        found: list[str] = []
        for marker, kind in MARKERS.items():
            if (root / marker).exists():
                found.append(marker)
                if kind not in kinds:
                    kinds.append(kind)

        subprojects = []
        for child in sorted(root.iterdir()):
            if child.is_dir() and not child.name.startswith("."):
                if any((child / m).exists() for m in MARKERS):
                    subprojects.append(child.name)

        return {
            "path": str(root),
            "kinds": kinds,
            "markers": found,
            "isGitRepository": (root / ".git").exists(),
            "subprojects": subprojects[:20],
        }

    return await asyncio.to_thread(_inspect)


@skill(
    name="find_repositories",
    capability="code.inspect",
    description=(
        "Find git repositories under a folder. Use to locate the user's projects "
        "before asking about a specific one."
    ),
    parameters={
        "directory": {"type": "string", "description": "Folder to search"},
        "depth": {"type": "integer", "description": "How many levels deep (default 3)"},
    },
    required=("directory",),
    summarise=lambda a: f"Find git repositories under {a.get('directory')}",
)
async def find_repositories(directory: str, depth: int = 3) -> dict[str, Any]:
    root = _resolve_dir(directory)
    limit = max(1, min(depth, 5))

    def _walk() -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = []

        def descend(path: Path, level: int) -> None:
            if level > limit or len(found) >= 60:
                return
            try:
                entries = list(path.iterdir())
            except (PermissionError, OSError):
                return
            if any(e.name == ".git" for e in entries):
                found.append({"path": str(path), "name": path.name})
                return  # do not descend into a repository's own subfolders
            for entry in entries:
                if entry.is_dir() and not entry.name.startswith((".", "node_modules")):
                    descend(entry, level + 1)

        descend(root, 1)
        return found

    repositories = await asyncio.to_thread(_walk)
    return {"searched": str(root), "count": len(repositories), "repositories": repositories}
