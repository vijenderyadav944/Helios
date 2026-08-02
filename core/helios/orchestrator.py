"""The orchestrator.

Owns agent lifecycle, holds the conversation, and turns a user command into work. In
Phase 0 that means routing conversation through the model router and streaming the
answer back. Phase 1 puts the Planner between the two, so intent is decomposed into
steps before anything executes — the seam for that is `handle_command`.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from typing import Any

from helios.agents import (
    Agent,
    AutomationAgent,
    BrowserAgent,
    CodingAgent,
    CommsAgent,
    DeviceAgent,
    FileAgent,
    HealthAgent,
    OrchestratorAgent,
    ProductivityAgent,
    SecurityAgent,
    VisionAgent,
    VoiceAgent,
    roster_snapshot,
)
from helios.agents.planner import PlanRejected, PlannerAgent
from helios.bus import Event, bus
from helios.config import Settings
from helios.interaction import interaction
from helios.memory import MemoryAgent
from helios.skills import skill_registry  # noqa: F401  (importing registers the skills)
from helios.permissions import ActionRequest, audit_log, engine
from helios.providers import Message, ProviderError, RouterError, model_router as router
from helios.voice import voice_pipeline

log = logging.getLogger(__name__)

SYSTEM_PROMPT = """You are HELIOS, an AI operating system running on the user's own machine.

Be calm, professional, and brief. Report what you did, not what you are about to try.
State facts plainly and never invent system readings — if you do not have a value, say
so. When an action needs permission, explain what it will do in one sentence before
asking. Never claim to have completed something you have not.
"""

MAX_HISTORY = 40


class Orchestrator:
    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or Settings.load()
        self.agents: dict[str, Agent] = {}
        self.history: list[Message] = []
        self.started_at: float = 0.0
        self._unsubs: list[Any] = []

    # ---- lifecycle --------------------------------------------------------

    async def start(self) -> None:
        self.started_at = time.time()
        log.info("HELIOS orchestrator starting")

        for agent in (
            OrchestratorAgent(),
            HealthAgent(),
            PlannerAgent(),
            MemoryAgent(settings=self.settings),
            VoiceAgent(),
            VisionAgent(),
            FileAgent(),
            CodingAgent(),
            BrowserAgent(),
            CommsAgent(),
            ProductivityAgent(),
            AutomationAgent(),
            DeviceAgent(),
            SecurityAgent(),
        ):
            self.agents[agent.spec.id] = agent
            try:
                await agent.start()
            except Exception:
                # One agent failing to start must not take the daemon with it — the
                # HUD will show it degraded and everything else keeps working.
                log.exception("agent %s failed to start", agent.spec.id)

        self._unsubs.append(
            bus.subscribe("command.received", self._on_command, name="orchestrator")
        )

        if self.settings.voice.enabled and self.settings.voice.wake_word_enabled:
            try:
                await voice_pipeline.start_listening()
            except Exception as exc:
                log.warning("wake word listener did not start: %s", exc)

        await bus.publish(
            "system.ready",
            {"agents": len(self.agents), "version": _version()},
            source="orchestrator",
        )
        log.info("HELIOS ready — %d agents live", len(self.agents))

    async def stop(self) -> None:
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        await voice_pipeline.stop_listening()
        await asyncio.gather(
            *(a.stop() for a in self.agents.values()), return_exceptions=True
        )
        self.agents.clear()
        await bus.publish("system.stopped", {}, source="orchestrator")

    # ---- commands ---------------------------------------------------------

    async def _on_command(self, event: Event) -> None:
        text = (event.payload.get("text") or "").strip()
        if text:
            asyncio.create_task(
                self.handle_command(
                    text,
                    origin=event.payload.get("origin", "text"),
                    correlation_id=event.correlation_id,
                    speak=event.payload.get("speak", False),
                )
            )

    async def handle_command(
        self,
        text: str,
        *,
        origin: str = "text",
        correlation_id: str | None = None,
        speak: bool = False,
    ) -> str:
        """One user turn.

        The Planner sees it first and decides whether this is a question to answer or
        work to do. Questions fall through to a normal conversation turn; work becomes
        a plan the user approves in one look before any of it runs.
        """
        correlation_id = correlation_id or uuid.uuid4().hex[:12]
        self.history.append(Message("user", text))
        del self.history[:-MAX_HISTORY]

        await bus.publish(
            "conversation.turn",
            {"role": "user", "text": text, "origin": origin},
            source="orchestrator",
            correlation_id=correlation_id,
        )

        memory = self.agents.get("memory")
        recalled = ""
        if isinstance(memory, MemoryAgent):
            recalled = await memory.context_for(text)

        # Machine state and memory are facts both paths need. The conversational
        # persona is not: appending it to the planner prompt tells the model to be a
        # brief chat assistant at the same time as demanding JSON, and it obeys the
        # last instruction it read rather than producing a plan.
        context = _context_block(self.agents) + recalled
        system = SYSTEM_PROMPT + context

        planned = await self._try_plan(text, context, correlation_id)
        if planned is not None:
            return await self._finish(planned, correlation_id, speak)

        async def _run() -> str:
            parts: list[str] = []
            async for chunk in router.chat(
                self.history,
                task="conversation",
                system=system,
                correlation_id=correlation_id,
            ):
                if chunk.delta:
                    parts.append(chunk.delta)
                    await bus.publish(
                        "conversation.delta",
                        {"text": chunk.delta},
                        source="orchestrator",
                        correlation_id=correlation_id,
                    )
            return "".join(parts)

        try:
            reply = await engine.execute(
                ActionRequest(
                    capability="model.infer",
                    actor="orchestrator",
                    summary=f"Answer: {text[:80]}",
                    correlation_id=correlation_id,
                ),
                _run,
            )
        except (RouterError, ProviderError) as exc:
            # A missing provider and an unreachable one are both the user's to fix, and
            # both should read as a sentence in the conversation rather than a 500.
            reply = str(exc)
            await bus.publish(
                "conversation.error",
                {"text": reply},
                source="orchestrator",
                correlation_id=correlation_id,
            )
            await bus.publish(
                "conversation.turn",
                {"role": "assistant", "text": reply, "error": True},
                source="orchestrator",
                correlation_id=correlation_id,
            )
            return reply

        return await self._finish(reply, correlation_id, speak)

    async def _try_plan(
        self, text: str, context: str, correlation_id: str
    ) -> str | None:
        """Let the Planner take the turn if it is work rather than a question.

        Returns the reply to send, or None to fall through to a conversation turn.
        Any planner problem falls through too — a planner that cannot parse its own
        output should degrade to a normal answer, not break the conversation.
        """
        planner = self.agents.get("planner")
        if not isinstance(planner, PlannerAgent):
            return None

        try:
            plan, reply = await planner.propose(
                text,
                # Everything before this turn. Without it the planner cannot resolve
                # "open YouTube in it" against the browser it opened a minute ago.
                history=self.history[:-1],
                context=context,
                correlation_id=correlation_id,
            )
        except PlanRejected as exc:
            log.info("planner output rejected, answering conversationally: %s", exc)
            return None
        except (RouterError, ProviderError) as exc:
            return str(exc)

        if plan is None:
            return reply  # a question; None falls through to conversation

        if plan.needs_approval and not await planner.request_approval(
            plan, correlation_id=correlation_id
        ):
            return planner.summarise(plan)

        await planner.execute(plan, correlation_id=correlation_id)
        return await planner.report(plan, correlation_id=correlation_id)

    async def _finish(self, reply: str, correlation_id: str, speak: bool) -> str:
        self.history.append(Message("assistant", reply))
        await bus.publish(
            "conversation.turn",
            {"role": "assistant", "text": reply},
            source="orchestrator",
            correlation_id=correlation_id,
        )

        if speak and reply.strip():
            try:
                # aloud=True: this path is for callers with no UI of their own — the
                # wake word and the CLI. The HUD plays its own audio instead, so the
                # sound comes from the machine the user is actually sitting at.
                await voice_pipeline.speak(reply, correlation_id=correlation_id, aloud=True)
            except Exception as exc:
                log.warning("could not speak reply: %s", exc)

        return reply

    # ---- state for the HUD ------------------------------------------------

    def snapshot(self) -> dict[str, Any]:
        health = self.agents.get("health")
        reading = getattr(health, "last_reading", {}) or {}
        ok, broken = audit_log.verify()

        # Alerts drive the sunspots, so every agent that raises them has to be merged
        # here — a security finding the star does not show is a security finding the
        # user does not see.
        alerts = list(reading.get("alerts", []))
        for agent in self.agents.values():
            if agent.spec.id != "health":
                alerts.extend(getattr(agent, "alerts", []) or [])
        return {
            "version": _version(),
            "uptime": round(time.time() - self.started_at) if self.started_at else 0,
            "agents": roster_snapshot(self.agents),
            "health": reading,
            "score": reading.get("score"),
            "alerts": alerts,
            "providers": [
                {
                    "id": c.id,
                    "name": c.spec.name,
                    "tier": c.spec.tier,
                    "model": c.default_model,
                }
                for c in router.usable()
            ],
            "voice": {
                "listening": voice_pipeline.listening,
                "enabled": self.settings.voice.enabled,
            },
            "permissions": {"pending": engine.pending(), "undoable": engine.undoable()},
            "questions": interaction.pending(),
            "audit": {"intact": ok, "brokenAt": broken},
        }


def _context_block(agents: dict[str, Agent]) -> str:
    health = agents.get("health")
    reading = getattr(health, "last_reading", None)
    if not reading:
        return ""
    cpu = reading["cpu"]["percent"]
    mem = reading["memory"]["percent"]
    alerts = reading.get("alerts", [])
    lines = [
        "\n\nCurrent machine state (live, from the Health Agent):",
        f"- CPU {cpu:.0f}%, memory {mem:.0f}%, health score {reading.get('score')}/100",
    ]
    for disk in reading.get("disks", [])[:3]:
        lines.append(f"- Disk {disk['mount']} {disk['percent']:.0f}% used")
    if alerts:
        lines.append("- Open alerts: " + "; ".join(a["title"] for a in alerts))
    return "\n".join(lines)


def _version() -> str:
    from helios import __version__

    return __version__


orchestrator = Orchestrator()
