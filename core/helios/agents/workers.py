"""The remaining agents.

Each of these is a real, running agent with a narrow first version rather than a stub:
it starts, does actual work, and reports honest state. What each one does *not* yet do
is recorded in its `scope` so the HUD and the roadmap tell the same story.

Grouped in one module because they share a shape — a light periodic observation plus
ownership of a family of skills — and splitting eight near-identical files apart would
make the differences harder to see, not easier.
"""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import psutil

from helios.agents.base import BY_ID, Agent, AgentSpec, AgentState
from helios.bus import Event, bus
from helios.skills import SkillError
from helios.skills import skill_registry as registry

log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Voice
# ---------------------------------------------------------------------------


@dataclass
class VoiceAgent(Agent):
    """Owns the speech pipeline's lifecycle and reports which engines can run."""

    spec: AgentSpec = field(default_factory=lambda: BY_ID["voice"])
    interval: float = 60.0
    subscriptions: tuple[str, ...] = (
        "voice.*",
        # Approvals raised during a spoken turn are answered aloud rather than sending
        # the user back to the window they deliberately did not have to open.
        "permission.prompt",
        "plan.approval",
        "conversation.turn",
    )

    engines: dict[str, Any] = field(default_factory=dict, init=False)
    heard: int = field(default=0, init=False)

    hotkey_error: str | None = field(default=None, init=False)
    hotkey: str | None = field(default=None, init=False)
    overlay_running: bool = field(default=False, init=False)

    async def on_start(self) -> None:
        await self._refresh()
        # Warm the speech model out of band. The first download is minutes long, and
        # paying for it when the user first presses the key is indistinguishable from
        # a hang — which is exactly how it was reported.
        asyncio.create_task(self._warm())
        await self._bind_hotkey()
        self._start_overlay()

    # Tried in order when the configured combination is already taken. Plenty of
    # applications claim Ctrl+Shift+Space, and being left with no hotkey at all is a
    # much worse outcome than being given a different one and told so.
    HOTKEY_FALLBACKS = ("ctrl+alt+space", "ctrl+shift+j", "ctrl+alt+h", "win+shift+h")

    async def _bind_hotkey(self) -> None:
        from helios.config import Settings
        from helios.hotkey import HotkeyError, listener
        from helios.voice import voice_pipeline as pipeline

        settings = Settings.load()
        if not settings.voice.enabled or not settings.voice.hotkey_enabled:
            return

        preferred = settings.voice.hotkey
        candidates = [preferred, *(c for c in self.HOTKEY_FALLBACKS if c != preferred)]

        for candidate in candidates:
            listener.bind(candidate, pipeline.listen_once)
            try:
                await listener.start()
            except HotkeyError as exc:
                listener.reset()
                self.hotkey_error = str(exc)
                continue

            self.hotkey_error = None
            self.hotkey = candidate
            if candidate != preferred:
                log.warning(
                    "%s was already taken by another application — using %s instead. "
                    "Set a different one with `helios voice hotkey <combination>`.",
                    preferred,
                    candidate,
                )
            return

        log.warning(
            "no voice hotkey could be registered; every candidate is already in use. "
            "Pick a free one with `helios voice hotkey <combination>`."
        )

    def _start_overlay(self) -> None:
        """Launch the floating indicator as a separate process."""
        from helios.config import Settings

        settings = Settings.load()
        if not settings.voice.enabled or not settings.voice.overlay:
            return

        import subprocess
        import sys

        try:
            subprocess.Popen(
                [sys.executable, "-m", "helios.overlay"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            self.overlay_running = True
        except Exception as exc:
            log.info("could not start the overlay: %s", exc)

    async def _warm(self) -> None:
        from helios.voice import voice_pipeline as pipeline

        await pipeline.warm()
        await self._refresh()

    async def tick(self) -> None:
        # Engines become available when the user installs a package or adds a key.
        await self._refresh()

    async def _refresh(self) -> None:
        from helios.voice import voice_pipeline as pipeline

        self.engines = await asyncio.to_thread(lambda: pipeline.status()["engines"])

    async def handle(self, event: Event) -> None:
        from helios.voice import voice_pipeline as pipeline

        if event.topic == "voice.transcript":
            self.heard += 1
            return
        if event.topic == "voice.wake":
            await self.working("Wake word heard", event.correlation_id)
            await self.set_state(AgentState.IDLE)
            return

        if event.topic == "conversation.turn":
            if event.payload.get("role") == "assistant":
                pipeline.end_voice_turn(event.correlation_id)
            return

        if not pipeline.is_voice_turn(event.correlation_id):
            return  # typed turns confirm in the HUD, where the user already is

        # Answering runs as its own task: the prompt is waiting on a future that only
        # resolves once we have spoken and listened, and blocking the bus handler here
        # would deadlock the very event we are responding to.
        if event.topic == "permission.prompt":
            asyncio.create_task(pipeline.confirm_permission(dict(event.payload)))
        elif event.topic == "plan.approval":
            asyncio.create_task(pipeline.confirm_plan(dict(event.payload)))

    def snapshot(self) -> dict[str, Any]:
        from helios.voice import voice_pipeline as pipeline

        base = super().snapshot()
        ready = {
            kind: [e["name"] for e in group.values() if e.get("ready")]
            for kind, group in self.engines.items()
            if isinstance(group, dict) and kind in ("stt", "tts")
        }
        from helios.config import Settings
        from helios.hotkey import listener

        settings = Settings.load()
        base["voice"] = {
            "listening": pipeline.listening,
            "capturing": pipeline.capturing,
            "utterances": self.heard,
            "ready": ready,
            # The one actually registered, which may not be the one configured.
            "hotkey": self.hotkey if listener.running else None,
            "hotkeyConfigured": settings.voice.hotkey,
            "hotkeyError": self.hotkey_error,
            "overlay": self.overlay_running,
        }
        return base


# ---------------------------------------------------------------------------
# Vision
# ---------------------------------------------------------------------------


@dataclass
class VisionAgent(Agent):
    """Tracks which application is in front. Capture stays on-demand and level 2."""

    spec: AgentSpec = field(default_factory=lambda: BY_ID["vision"])
    interval: float = 15.0
    scope: str = "window titles and on-demand capture; OCR and UI understanding to come"

    foreground: dict[str, Any] | None = field(default=None, init=False)
    _available: bool = field(default=True, init=False)

    async def tick(self) -> None:
        if not self._available or sys.platform != "win32":
            return
        try:
            result = await registry.run("list_windows", {}, actor="vision")
        except SkillError as exc:
            self._available = False
            log.info("vision agent cannot read windows: %s", exc)
            return
        except Exception:
            log.exception("vision agent failed to read windows")
            return

        current = result.get("foreground")
        if current and (not self.foreground or current["title"] != self.foreground["title"]):
            self.foreground = current
            await bus.publish(
                "vision.foreground",
                {"title": current["title"], "process": current["process"]},
                source="vision",
            )

    def snapshot(self) -> dict[str, Any]:
        base = super().snapshot()
        base["vision"] = {
            "foreground": self.foreground,
            "captureOnDemandOnly": True,
            "scope": self.scope,
        }
        return base


# ---------------------------------------------------------------------------
# File
# ---------------------------------------------------------------------------


@dataclass
class FileAgent(Agent):
    """Watches Downloads for new arrivals — the hook proactive help hangs off."""

    spec: AgentSpec = field(default_factory=lambda: BY_ID["file"])
    interval: float = 30.0
    scope: str = "search, read, write, move, recoverable delete; organisation and dedup to come"

    watched: Path | None = field(default=None, init=False)
    _seen: set[str] = field(default_factory=set, init=False)
    _primed: bool = field(default=False, init=False)

    async def on_start(self) -> None:
        downloads = Path.home() / "Downloads"
        self.watched = downloads if downloads.is_dir() else None

    async def tick(self) -> None:
        if self.watched is None:
            return

        def _scan() -> set[str]:
            try:
                return {p.name for p in self.watched.iterdir() if p.is_file()}  # type: ignore[union-attr]
            except OSError:
                return set()

        names = await asyncio.to_thread(_scan)

        # The first pass records what was already there; everything is "new" otherwise.
        if not self._primed:
            self._seen = names
            self._primed = True
            return

        for name in sorted(names - self._seen):
            await bus.publish(
                "file.downloaded",
                {"name": name, "folder": str(self.watched)},
                source="file",
            )
        self._seen = names

    def snapshot(self) -> dict[str, Any]:
        base = super().snapshot()
        base["file"] = {
            "watching": str(self.watched) if self.watched else None,
            "knownFiles": len(self._seen),
            "scope": self.scope,
        }
        return base


# ---------------------------------------------------------------------------
# Coding
# ---------------------------------------------------------------------------


@dataclass
class CodingAgent(Agent):
    """Finds your repositories and notices uncommitted work."""

    spec: AgentSpec = field(default_factory=lambda: BY_ID["coding"])
    interval: float = 600.0
    scope: str = "repository status and project detection; writing and reviewing code to come"

    repositories: list[dict[str, Any]] = field(default_factory=list, init=False)
    dirty: list[str] = field(default_factory=list, init=False)

    async def tick(self) -> None:
        if not shutil.which("git"):
            return

        await self.working("Scan repositories")
        roots = [Path.home() / "Desktop", Path.home() / "Documents", Path.home() / "Projects"]
        found: list[dict[str, Any]] = []

        for root in roots:
            if not root.is_dir():
                continue
            try:
                result = await registry.run(
                    "find_repositories", {"directory": str(root), "depth": 3}, actor="coding"
                )
                found.extend(result.get("repositories", []))
            except SkillError:
                continue
            except Exception:
                log.exception("repository scan failed under %s", root)

        self.repositories = found[:40]

        dirty: list[str] = []
        for repo in self.repositories[:12]:  # bounded: git status is not free
            try:
                status = await registry.run(
                    "git_status", {"directory": repo["path"]}, actor="coding"
                )
                if not status.get("clean"):
                    dirty.append(f"{repo['name']} ({status['changedFiles']} changed)")
            except Exception:
                continue

        self.dirty = dirty
        await self.set_state(AgentState.IDLE)
        if dirty:
            await bus.publish(
                "coding.uncommitted", {"repositories": dirty}, source="coding"
            )

    def snapshot(self) -> dict[str, Any]:
        base = super().snapshot()
        base["coding"] = {
            "repositories": len(self.repositories),
            "uncommitted": self.dirty,
            "scope": self.scope,
        }
        return base


# ---------------------------------------------------------------------------
# Browser
# ---------------------------------------------------------------------------


@dataclass
class BrowserAgent(Agent):
    """Opens pages and searches. Full automation needs a driver — that is Phase 5."""

    spec: AgentSpec = field(default_factory=lambda: BY_ID["browser"])
    interval: float = 120.0
    scope: str = "opening pages and searches; form filling and extraction to come"

    default_browser: str | None = field(default=None, init=False)
    running: list[str] = field(default_factory=list, init=False)

    KNOWN = ("chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe", "vivaldi.exe")

    async def on_start(self) -> None:
        self.default_browser = await asyncio.to_thread(_default_browser)

    async def tick(self) -> None:
        def _scan() -> list[str]:
            seen = set()
            for proc in psutil.process_iter(["name"]):
                name = (proc.info.get("name") or "").lower()
                if name in self.KNOWN:
                    seen.add(name)
            return sorted(seen)

        self.running = await asyncio.to_thread(_scan)

    def snapshot(self) -> dict[str, Any]:
        base = super().snapshot()
        base["browser"] = {
            "default": self.default_browser,
            "running": self.running,
            "scope": self.scope,
        }
        return base


def _default_browser() -> str | None:
    if sys.platform != "win32":
        return None
    try:
        import winreg

        key = (
            r"SOFTWARE\Microsoft\Windows\Shell\Associations\UrlAssociations"
            r"\https\UserChoice"
        )
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as handle:
            return str(winreg.QueryValueEx(handle, "ProgId")[0])
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Communication
# ---------------------------------------------------------------------------


@dataclass
class CommsAgent(Agent):
    """Desktop notifications today. Email and chat need accounts — Phase 5.

    Deliberately no credential handling: when messaging arrives it will delegate to the
    OS credential store, never store or type a password itself.
    """

    spec: AgentSpec = field(default_factory=lambda: BY_ID["comms"])
    subscriptions: tuple[str, ...] = ("alert.raised", "reminder.due")
    scope: str = "desktop notifications; email, chat and calls to come"

    delivered: int = field(default=0, init=False)
    channels: tuple[str, ...] = field(default=("desktop",), init=False)

    async def handle(self, event: Event) -> None:
        # Only critical alerts earn an interruption. Anything less belongs in the HUD,
        # where it waits until the user looks — the brief is explicit about not
        # drowning people in notifications.
        if event.topic == "alert.raised" and event.payload.get("severity") != "critical":
            return
        if event.topic == "reminder.due":
            return  # the productivity agent notifies for its own reminders

        title = str(event.payload.get("title") or "Helios")
        detail = str(event.payload.get("detail") or "")
        await self.working(f"Notify: {title}")
        try:
            await registry.run(
                "notify", {"title": title, "message": detail}, actor="comms"
            )
            self.delivered += 1
        except Exception as exc:
            log.info("could not deliver a notification: %s", exc)
        finally:
            await self.set_state(AgentState.IDLE)

    def snapshot(self) -> dict[str, Any]:
        base = super().snapshot()
        base["comms"] = {
            "channels": list(self.channels),
            "delivered": self.delivered,
            "scope": self.scope,
        }
        return base


# ---------------------------------------------------------------------------
# Device
# ---------------------------------------------------------------------------


@dataclass
class DeviceAgent(Agent):
    """This device's identity. Pairing and cross-device sync are Phase 6."""

    spec: AgentSpec = field(default_factory=lambda: BY_ID["device"])
    interval: float = 300.0
    scope: str = "this device only; pairing, clipboard and file sync to come"

    identity: dict[str, Any] = field(default_factory=dict, init=False)

    async def on_start(self) -> None:
        self.identity = await asyncio.to_thread(_device_identity)

    async def tick(self) -> None:
        self.identity["network"] = await asyncio.to_thread(_network_summary)

    def snapshot(self) -> dict[str, Any]:
        base = super().snapshot()
        base["device"] = {**self.identity, "paired": [], "scope": self.scope}
        return base


def _device_identity() -> dict[str, Any]:
    import platform

    return {
        "name": platform.node(),
        "platform": f"{platform.system()} {platform.release()}",
        "version": platform.version(),
        "architecture": platform.machine(),
        "cores": psutil.cpu_count(logical=False) or psutil.cpu_count() or 1,
        "memoryGb": round(psutil.virtual_memory().total / 1_000_000_000, 1),
        "user": os.environ.get("USERNAME") or os.environ.get("USER") or "",
        "bootedAt": psutil.boot_time(),
    }


def _network_summary() -> dict[str, Any]:
    addresses: list[str] = []
    for name, entries in psutil.net_if_addrs().items():
        for entry in entries:
            # IPv4, non-loopback, non-APIPA — the addresses a person would recognise.
            if entry.family.name == "AF_INET" and not entry.address.startswith(
                ("127.", "169.254.")
            ):
                addresses.append(f"{name}: {entry.address}")
    return {"addresses": addresses, "checked": time.time()}
