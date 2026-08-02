"""Agent base class and the roster.

An agent owns one responsibility, publishes what it learns onto the bus, and reaches
the outside world only through the permission engine. The roster below is the full set
Helios is designed around — agents not yet implemented are declared as `planned` so the
HUD can draw the complete orbit and show honestly what is and isn't live.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from helios.bus import Event, bus

log = logging.getLogger(__name__)


class AgentState(str, Enum):
    OFFLINE = "offline"  # implemented, not started
    IDLE = "idle"
    WORKING = "working"
    DEGRADED = "degraded"  # running but something is wrong
    PLANNED = "planned"  # not built yet


@dataclass(frozen=True, slots=True)
class AgentSpec:
    id: str
    name: str
    glyph: str  # single character shown in the orbit rail
    summary: str
    # Position on the orbital ring, 0-1. Fixed per agent so a given agent's flares
    # always erupt from the same place and become recognisable over time.
    sector: float
    implemented: bool = False
    # Things you can actually say to reach this agent. Agents are not invoked by name —
    # you ask for an outcome and the planner picks the skills — so without examples the
    # roster looks like a list of lights that do nothing.
    examples: tuple[str, ...] = ()


ROSTER: tuple[AgentSpec, ...] = (
    AgentSpec(
        "orchestrator", "Orchestrator", "◉",
        "Routes requests, plans work, recovers from failure", 0.000, True,
        ("What can you do?", "Undo that", "Stop"),
    ),
    AgentSpec(
        "health", "Health", "◐",
        "CPU, memory, disk, thermals, battery, network", 0.077, True,
        ("How is my machine doing?", "What is using the most memory?",
         "How much space is left on C?", "Is anything running hot?"),
    ),
    AgentSpec(
        "planner", "Planner", "◇",
        "Breaks goals into steps and estimates risk", 0.154, True,
        ("Tidy my downloads folder", "Find my biggest files and show me"),
    ),
    AgentSpec(
        "memory", "Memory", "◈",
        "Conversations, projects, preferences, knowledge graph", 0.231, True,
        ("Remember that I prefer plans before code", "What do you know about my projects?",
         "What did we talk about yesterday?"),
    ),
    AgentSpec(
        "voice", "Voice", "◍",
        "Wake word, speech to text, speech back", 0.308, True,
        ("Ctrl+Shift+Space, then speak", "Say it again", "Stop talking"),
    ),
    AgentSpec(
        "vision", "Vision", "◎",
        "Reads the screen, clicks, types and scrolls", 0.385, True,
        ("What am I watching?", "What is on my screen?",
         "Click the play button", "Scroll down"),
    ),
    AgentSpec(
        "file", "File", "▤",
        "Search, read, write, move, recoverable delete", 0.462, True,
        ("Find every PDF in Downloads", "What is in my Documents folder?",
         "Read my notes file", "Move that file to the desktop"),
    ),
    AgentSpec(
        "coding", "Coding", "⌘",
        "Repository status and project detection", 0.538, True,
        ("Do I have uncommitted changes?", "What projects do I have?",
         "What is the git status of Helios?"),
    ),
    AgentSpec(
        "browser", "Browser", "◫",
        "Opens pages and searches", 0.615, True,
        ("Open YouTube in Brave", "Search the web for X", "Search YouTube for Y"),
    ),
    AgentSpec(
        "comms", "Communication", "◇",
        "Desktop notifications; email and chat to come", 0.692, True,
        ("Notify me when the build finishes", "Send me a reminder notification"),
    ),
    AgentSpec(
        "productivity", "Productivity", "▦",
        "Reminders; calendar and tasks to come", 0.769, True,
        ("Remind me in 20 minutes to stretch", "What reminders do I have?",
         "Cancel that reminder"),
    ),
    AgentSpec(
        "automation", "Automation", "⟳",
        "Rules that run a skill when an event fires", 0.846, True,
        ("Notify me whenever a file lands in Downloads", "What automations do I have?"),
    ),
    AgentSpec(
        "device", "Device", "◱",
        "This machine, apps and media control", 0.923, True,
        ("Open Spotify", "Search Spotify for bairan", "Pause the music",
         "Skip this track", "Turn the volume down"),
    ),
    AgentSpec(
        "security", "Security", "⬡",
        "Defences, exposure and persistence — posture, not malware detection", 0.962, True,
        ("Is my antivirus on?", "What ports are open?",
         "What runs at startup?", "Are there Windows updates pending?"),
    ),
)

BY_ID: dict[str, AgentSpec] = {a.id: a for a in ROSTER}


@dataclass
class Agent:
    """Subclass and implement `tick` for periodic work, `handle` for events."""

    spec: AgentSpec
    interval: float | None = None  # seconds between ticks; None = event-driven only
    subscriptions: tuple[str, ...] = ()

    state: AgentState = field(default=AgentState.OFFLINE, init=False)
    last_error: str | None = field(default=None, init=False)
    _task: asyncio.Task[None] | None = field(default=None, init=False, repr=False)
    _unsubs: list[Any] = field(default_factory=list, init=False, repr=False)

    # ---- lifecycle --------------------------------------------------------

    async def start(self) -> None:
        for pattern in self.subscriptions:
            self._unsubs.append(bus.subscribe(pattern, self._on_event, name=self.spec.id))
        await self.on_start()
        await self.set_state(AgentState.IDLE)
        if self.interval:
            self._task = asyncio.create_task(self._loop(), name=f"agent-{self.spec.id}")

    async def stop(self) -> None:
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        await self.on_stop()
        await self.set_state(AgentState.OFFLINE)

    async def _loop(self) -> None:
        assert self.interval
        while True:
            try:
                await self.tick()
                if self.state is AgentState.DEGRADED:
                    self.last_error = None
                    await self.set_state(AgentState.IDLE)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.exception("%s tick failed", self.spec.id)
                self.last_error = str(exc)
                await self.set_state(AgentState.DEGRADED)
            await asyncio.sleep(self.interval)

    async def _on_event(self, event: Event) -> None:
        try:
            await self.handle(event)
        except Exception as exc:
            log.exception("%s failed handling %s", self.spec.id, event.topic)
            self.last_error = str(exc)
            await self.set_state(AgentState.DEGRADED)

    # ---- state ------------------------------------------------------------

    async def set_state(self, state: AgentState) -> None:
        if self.state is state:
            return
        self.state = state
        await bus.publish(
            "agent.state",
            {"agent": self.spec.id, "state": state.value, "error": self.last_error},
            source=self.spec.id,
        )

    async def working(self, summary: str, correlation_id: str | None = None) -> None:
        """Announce a unit of work. The HUD draws this as a flare from the agent's sector."""
        await self.set_state(AgentState.WORKING)
        await bus.publish(
            "agent.working",
            {"agent": self.spec.id, "summary": summary, "sector": self.spec.sector},
            source=self.spec.id,
            correlation_id=correlation_id,
        )

    # ---- overrides --------------------------------------------------------

    async def on_start(self) -> None: ...
    async def on_stop(self) -> None: ...
    async def tick(self) -> None: ...
    async def handle(self, event: Event) -> None: ...

    def snapshot(self) -> dict[str, Any]:
        return {
            "id": self.spec.id,
            "name": self.spec.name,
            "glyph": self.spec.glyph,
            "summary": self.spec.summary,
            "sector": self.spec.sector,
            "state": self.state.value,
            "error": self.last_error,
            "implemented": self.spec.implemented,
            "examples": list(self.spec.examples),
        }


@dataclass
class OrchestratorAgent(Agent):
    """The coordinator, represented in the roster so its state is visible like any other.

    It holds no loop of its own — the Orchestrator object drives everything — but it
    reports whether routing and the agent supervisor are actually up.
    """

    spec: AgentSpec = field(default_factory=lambda: BY_ID["orchestrator"])
    subscriptions: tuple[str, ...] = ("command.received", "conversation.turn")

    handled: int = field(default=0, init=False)

    async def handle(self, event: Event) -> None:
        if event.topic == "command.received" or (
            event.topic == "conversation.turn" and event.payload.get("role") == "user"
        ):
            self.handled += 1

    def snapshot(self) -> dict[str, Any]:
        base = super().snapshot()
        base["orchestrator"] = {"turns": self.handled}
        return base


def roster_snapshot(live: dict[str, Agent]) -> list[dict[str, Any]]:
    """Every agent in the roster, live ones with real state and the rest as planned."""
    out = []
    for spec in ROSTER:
        agent = live.get(spec.id)
        if agent is not None:
            out.append(agent.snapshot())
        else:
            out.append(
                {
                    "id": spec.id,
                    "name": spec.name,
                    "glyph": spec.glyph,
                    "summary": spec.summary,
                    "sector": spec.sector,
                    "state": AgentState.PLANNED.value,
                    "error": None,
                    "implemented": spec.implemented,
                    "examples": list(spec.examples),
                }
            )
    return out
