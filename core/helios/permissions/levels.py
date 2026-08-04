"""Permission levels and the capability registry.

An agent cannot invent a capability at runtime. If it is not registered here, the
engine denies it. That is deliberate: a typo in an agent should fail closed, and the
full set of things Helios is able to do should be readable in one file.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum


class Level(IntEnum):
    READ_ONLY = 0  # observe; changes nothing
    SAFE = 1  # open apps, search, read files, view settings
    MEDIUM = 2  # browser automation, install software, move files, edit documents
    HIGH = 3  # delete files, terminal, registry, firewall, system settings
    CRITICAL = 4  # disk format, factory reset, credentials, boot config, remote exec

    @property
    def label(self) -> str:
        return {
            0: "Read only",
            1: "Safe",
            2: "Medium risk",
            3: "High risk",
            4: "Critical",
        }[int(self)]


@dataclass(frozen=True, slots=True)
class Capability:
    id: str
    level: Level
    summary: str
    reversible: bool = True
    # How the undo journal restores this. None means genuinely irreversible, which
    # forces confirmation regardless of the configured policy.
    undo: str | None = None


def _cap(
    id: str, level: Level, summary: str, reversible: bool = True, undo: str | None = None
) -> tuple[str, Capability]:
    return id, Capability(id, level, summary, reversible, undo)


CAPABILITIES: dict[str, Capability] = dict(
    [
        # -- level 0 : observation ------------------------------------------
        _cap("system.telemetry.read", Level.READ_ONLY, "Read CPU, memory, disk and temperature"),
        _cap("system.processes.read", Level.READ_ONLY, "List running processes"),
        _cap("system.network.read", Level.READ_ONLY, "Read network interfaces and connections"),
        _cap("memory.read", Level.READ_ONLY, "Read stored memory and conversation history"),
        _cap("audit.read", Level.READ_ONLY, "Read the action audit log"),
        _cap("security.audit", Level.READ_ONLY, "Read security posture — defences, startup items, open ports"),
        _cap("device.read", Level.READ_ONLY, "Read this device's identity and capabilities"),
        _cap("code.inspect", Level.READ_ONLY, "Read repository status and project structure"),
        _cap("screen.read", Level.READ_ONLY, "Read window titles and the foreground application"),
        # -- level 1 : safe ---------------------------------------------------
        _cap("file.read", Level.SAFE, "Read a file's contents"),
        _cap("file.search", Level.SAFE, "Search the filesystem"),
        _cap("app.launch", Level.SAFE, "Open an application"),
        _cap("settings.read", Level.SAFE, "View system settings"),
        _cap("clipboard.read", Level.SAFE, "Read the clipboard"),
        _cap("memory.write", Level.SAFE, "Store something in memory", undo="memory.delete"),
        _cap("model.infer", Level.SAFE, "Send a prompt to a connected AI provider"),
        _cap("voice.listen", Level.SAFE, "Capture microphone audio for a single utterance"),
        _cap("voice.speak", Level.SAFE, "Speak a response aloud"),
        # Driving something already on screen — clicking a named link or video,
        # scrolling, the media transport keys, opening a page. Every one of these is
        # what a user does absent-mindedly a hundred times a day, and every one is
        # undone by clicking something else. Gating them behind a prompt taught people
        # to approve without reading, which is what makes the level 3 and 4 prompts
        # worth anything. The risk in "click" is not clicking — it is *what* is
        # clicked, so that judgement lives in `_RISKY_TARGET` in skills/screen.py.
        _cap("input.navigate", Level.SAFE, "Click a named on-screen element, scroll, or use the media keys"),
        _cap("browser.navigate", Level.SAFE, "Open a URL or run a web search"),
        # -- level 2 : medium -------------------------------------------------
        _cap("file.write", Level.MEDIUM, "Create or modify a file", undo="file.restore"),
        _cap("file.move", Level.MEDIUM, "Move or rename a file", undo="file.move_back"),
        _cap("file.compress", Level.MEDIUM, "Compress files into an archive"),
        _cap("clipboard.write", Level.MEDIUM, "Write to the clipboard", undo="clipboard.restore"),
        _cap("browser.interact", Level.MEDIUM, "Click, type and fill forms in the browser"),
        _cap("browser.download", Level.MEDIUM, "Download a file"),
        _cap("app.install", Level.MEDIUM, "Install software", undo="app.uninstall"),
        _cap("screen.capture", Level.MEDIUM, "Capture the screen for visual understanding"),
        _cap("input.control", Level.MEDIUM, "Move and click the mouse, and type on the keyboard", reversible=False),
        _cap("screen.inspect", Level.SAFE, "Read on-screen elements — buttons, links, fields"),
        _cap("automation.create", Level.MEDIUM, "Create an automation", undo="automation.delete"),
        _cap("device.notify", Level.MEDIUM, "Send a notification to a paired device"),
        # -- level 3 : high ---------------------------------------------------
        _cap("file.delete", Level.HIGH, "Delete a file", undo="file.restore_from_recycle"),
        _cap("file.encrypt", Level.HIGH, "Encrypt a file", undo="file.decrypt"),
        _cap("shell.execute", Level.HIGH, "Run a terminal command", reversible=False),
        _cap("process.kill", Level.HIGH, "Terminate a running process", reversible=False),
        _cap("registry.write", Level.HIGH, "Modify the Windows registry", undo="registry.restore"),
        _cap("firewall.modify", Level.HIGH, "Change firewall rules", undo="firewall.restore"),
        _cap("settings.write", Level.HIGH, "Change system settings", undo="settings.restore"),
        _cap("startup.modify", Level.HIGH, "Change startup programs", undo="startup.restore"),
        _cap("message.send", Level.HIGH, "Send an email or message on your behalf", reversible=False),
        _cap("network.share", Level.HIGH, "Share a file off this machine", reversible=False),
        # -- level 4 : critical ----------------------------------------------
        _cap("disk.format", Level.CRITICAL, "Format a disk or partition", reversible=False),
        _cap("system.reset", Level.CRITICAL, "Factory reset the system", reversible=False),
        _cap("credential.modify", Level.CRITICAL, "Change stored credentials", reversible=False),
        _cap("boot.modify", Level.CRITICAL, "Change boot configuration", reversible=False),
        _cap("device.remote_execute", Level.CRITICAL, "Run a command on another device", reversible=False),
        _cap("security.disable", Level.CRITICAL, "Disable a security protection", undo="security.enable"),
        _cap("plugin.grant_all", Level.CRITICAL, "Grant a plugin unrestricted access", undo="plugin.revoke"),
    ]
)


def lookup(capability_id: str) -> Capability | None:
    return CAPABILITIES.get(capability_id)


def by_level() -> dict[Level, list[Capability]]:
    out: dict[Level, list[Capability]] = {lvl: [] for lvl in Level}
    for cap in CAPABILITIES.values():
        out[cap.level].append(cap)
    return out
