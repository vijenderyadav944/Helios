"""System skills: launching applications, running commands, reading process state.

`run_command` is the sharpest tool in the box. It is level 3 and marked irreversible,
so it always confirms — and the confirmation shows the exact command string, because
approving "run a terminal command" tells the user nothing they need to decide with.
"""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
import sys
from pathlib import Path
from typing import Any

import psutil

from helios.skills.registry import SkillError, skill

log = logging.getLogger(__name__)

COMMAND_TIMEOUT = 120
MAX_OUTPUT = 20_000


@skill(
    name="launch_app",
    capability="app.launch",
    description=(
        "Open an application or a file with its default program. Give either an "
        "executable name on the PATH ('code', 'notepad') or a full path."
    ),
    parameters={
        "target": {"type": "string", "description": "Application name, or file to open"},
        "arguments": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Arguments to pass to the application",
        },
    },
    required=("target",),
    summarise=lambda a: f"Open {a.get('target')}",
)
async def launch_app(target: str, arguments: list[str] | None = None) -> dict[str, Any]:
    arguments = list(arguments or [])
    expanded = os.path.expandvars(str(target))

    executable = shutil.which(expanded)
    path = Path(expanded).expanduser()

    if executable:
        command = [executable, *arguments]
    elif path.exists():
        if sys.platform == "win32" and not arguments:
            # Let the shell pick the default program for documents and folders.
            await asyncio.to_thread(os.startfile, str(path))  # type: ignore[attr-defined]
            return {"opened": str(path), "via": "default program"}
        command = [str(path), *arguments]
    else:
        raise SkillError(
            f"could not find '{target}' — it is not on the PATH and not a file that exists"
        )

    process = await asyncio.create_subprocess_exec(
        *command,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )
    return {"opened": command[0], "arguments": arguments, "pid": process.pid}


@skill(
    name="run_command",
    capability="shell.execute",
    description=(
        "Run a shell command and return its output. Use only when no other skill "
        "does the job. Prefer the file skills for file work."
    ),
    parameters={
        "command": {"type": "string", "description": "The exact command to run"},
        "working_directory": {"type": "string", "description": "Folder to run it in"},
    },
    required=("command",),
    # The prompt shows the command verbatim; anything less is not informed consent.
    summarise=lambda a: f"Run: {a.get('command')}",
)
async def run_command(command: str, working_directory: str | None = None) -> dict[str, Any]:
    if not command.strip():
        raise SkillError("no command given")

    cwd = None
    if working_directory:
        cwd_path = Path(os.path.expandvars(working_directory)).expanduser()
        if not cwd_path.is_dir():
            raise SkillError(f"{cwd_path} is not a folder")
        cwd = str(cwd_path)

    if sys.platform == "win32":
        argv = ["powershell", "-NoProfile", "-NonInteractive", "-Command", command]
    else:
        argv = ["/bin/sh", "-c", command]

    process = await asyncio.create_subprocess_exec(
        *argv,
        cwd=cwd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        stdin=asyncio.subprocess.DEVNULL,  # never let a command block on input
    )

    try:
        stdout, stderr = await asyncio.wait_for(process.communicate(), COMMAND_TIMEOUT)
    except TimeoutError:
        process.kill()
        await process.wait()
        raise SkillError(
            f"command did not finish within {COMMAND_TIMEOUT}s and was stopped"
        ) from None

    return {
        "command": command,
        "exitCode": process.returncode,
        "stdout": _clip(stdout),
        "stderr": _clip(stderr),
    }


@skill(
    name="list_processes",
    capability="system.processes.read",
    description="List running processes, heaviest first, with CPU and memory use.",
    parameters={
        "limit": {"type": "integer", "description": "How many to return (default 15)"},
        "name_contains": {"type": "string", "description": "Only processes matching this"},
    },
    summarise=lambda a: (
        f"List processes matching '{a['name_contains']}'"
        if a.get("name_contains")
        else "List running processes"
    ),
)
async def list_processes(limit: int = 15, name_contains: str | None = None) -> dict[str, Any]:
    needle = (name_contains or "").lower()

    def _collect() -> list[dict[str, Any]]:
        found = []
        for proc in psutil.process_iter(["pid", "name", "memory_info", "cpu_percent"]):
            try:
                info = proc.info
                name = info.get("name") or ""
                if needle and needle not in name.lower():
                    continue
                memory = info.get("memory_info")
                found.append(
                    {
                        "pid": info["pid"],
                        "name": name,
                        "memoryMb": round(memory.rss / 1_048_576, 1) if memory else 0.0,
                        "cpu": info.get("cpu_percent") or 0.0,
                    }
                )
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        found.sort(key=lambda p: p["memoryMb"], reverse=True)
        return found[: max(1, min(limit, 100))]

    processes = await asyncio.to_thread(_collect)
    return {"count": len(processes), "processes": processes}


@skill(
    name="read_telemetry",
    capability="system.telemetry.read",
    # Spell out every field this returns. Left vaguer, the model reaches for a level-3
    # shell command to fetch things this level-0 skill already has — uptime especially —
    # which turns a question that needed no permission into one that blocks on approval.
    description=(
        "Read this machine's current state. Returns, with no permission prompt: "
        "cpu (percent, per-core, cores, threads, frequency); "
        "memory (percent, used, total, available, swap); "
        "disks (per drive: mount, percent used, free bytes, total bytes); "
        "network (send/receive rates and totals); "
        "battery (percent, plugged in, seconds left); "
        "gpus (name, load, memory, temperature); "
        "thermal (CPU temperature, null if the machine does not expose it); "
        "processes (count); "
        "uptime (SECONDS SINCE LAST BOOT); "
        "score (0-100 overall health) and any active alerts. "
        "Prefer this over any shell command for system information."
    ),
    parameters={},
    summarise=lambda _: "Read system telemetry",
)
async def read_telemetry() -> dict[str, Any]:
    from helios.orchestrator import orchestrator

    health = orchestrator.agents.get("health")
    reading = getattr(health, "last_reading", None)
    if not reading:
        raise SkillError("the health agent has not taken a reading yet")
    return reading


def _clip(raw: bytes) -> str:
    text = raw.decode("utf-8", errors="replace").strip()
    if len(text) > MAX_OUTPUT:
        return f"{text[:MAX_OUTPUT]}\n… ({len(text) - MAX_OUTPUT} more characters)"
    return text
