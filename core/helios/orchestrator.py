"""The orchestrator.

Owns agent lifecycle, holds the conversation, and turns a user command into work. In
Phase 0 that means routing conversation through the model router and streaming the
answer back. Phase 1 puts the Planner between the two, so intent is decomposed into
steps before anything executes — the seam for that is `handle_command`.
"""

from __future__ import annotations

import asyncio
import logging
import re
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
from helios.permissions import ActionRequest, audit_log, permission_engine as engine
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
            # Two kinds of memory, and both matter here. Relevant notes answer "what do
            # you know about X"; the working context answers "what did we just do",
            # which is what pronouns in the next sentence point at.
            recalled = await memory.working_context() + await memory.context_for(text)

        # Machine state and memory are facts both paths need. The conversational
        # persona is not: appending it to the planner prompt tells the model to be a
        # brief chat assistant at the same time as demanding JSON, and it obeys the
        # last instruction it read rather than producing a plan.
        context = _context_block(self.agents) + recalled
        system = SYSTEM_PROMPT + context

        # "Yes." on its own is not a goal. Spelling out what it is agreeing to is what
        # breaks the ask-agree-forget-ask loop.
        goal = _resolve_followup(text, self.history)

        planned = await self._try_plan(goal, context, correlation_id)
        if planned is not None:
            return await self._finish(text, planned, correlation_id, speak)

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

        return await self._finish(text, reply, correlation_id, speak)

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
            # The planner works the goal to completion, looking at what each step
            # returned before deciding the next — rather than running one batch and
            # waiting to be told again.
            reply = await planner.pursue(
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

        return reply or None  # nothing to do; fall through to a conversation turn

    async def _finish(
        self, goal: str, reply: str, correlation_id: str, speak: bool
    ) -> str:
        # The single exit point for every turn, which is why the working state is
        # recorded here: the planner path returns early, so anything written further
        # up was silently skipped for exactly the turns that mattered most.
        reply = _presentable(reply)
        # If this is the same answer as last time, the user is asking again *because*
        # that answer did not work. Repeating it is the worst available response.
        reply = self._not_again(reply)

        memory = self.agents.get("memory")
        if isinstance(memory, MemoryAgent) and reply.strip():
            await memory.note_working_state(goal, reply)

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

    def _not_again(self, reply: str) -> str:
        """Never give the same answer twice in a row.

        Observed, and it is as bad as it sounds: asked to press the `f` key, Helios
        replied "I already pressed f11 to toggle full screen" five times running while
        the user grew increasingly angry and told it, four separate ways, that it had
        misheard. Each repetition was the model reading its own earlier work out of
        context and reporting it again instead of acting.

        A repeat is not a harmless duplicate — it is proof the previous answer failed,
        because the user would not be asking again otherwise. So it is replaced with
        something that admits the loop and hands control back.
        """
        previous = next(
            (m.content for m in reversed(self.history) if m.role == "assistant"), ""
        )
        if not previous or not reply.strip():
            return reply
        if _same_answer(reply, previous):
            log.info("suppressing a repeated reply; answering honestly instead")
            return (
                "I gave you that same answer a moment ago, so it clearly did not work "
                "and repeating it is no use. Tell me what you saw happen and I will try "
                "something different — or name the exact key or button you want pressed "
                "and I will do just that."
            )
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


# Openers of the blocks Helios assembles into its own prompt. A weak model sometimes
# copies its instructions back out; observed once as a reply that answered the question
# and then printed the vault excerpts, the step transcript and 4 KB of raw element JSON.
# None of it is ever meant for the user, so the reply is cut at the first one seen.
_SCAFFOLDING = (
    "Steps already carried out in this task",
    "Relevant memory (from the user's vault)",
    "Actions you have already carried out",
    "If the goal is now met, reply in plain text",
    "Current machine state (live, from the Health Agent)",
    "Folders on this machine",
    "Earlier in this session, most recent last",
    "Available skills:",
)

# Said when a turn produces nothing at all. Silence reads as a crash, and the user is
# left unsure whether to repeat themselves — which is what happened to "fortuner song"
# and "play the first song", both of which got no reply whatsoever.
NOTHING_TO_SAY = (
    "Sorry — I did not manage to work that one out. Could you say it again, "
    "or tell me which part to start with?"
)


def _same_answer(a: str, b: str) -> str | bool:
    """Are these the same reply in substance?

    Compared on words rather than characters, because a model that regenerates the same
    thought rarely produces identical bytes — "I pressed f11 to toggle full screen" and
    "I already pressed `f11` to toggle full screen mode" are the same non-answer to
    someone who has now asked three times.
    """
    words_a = re.findall(r"[a-z0-9]+", a.lower())
    words_b = re.findall(r"[a-z0-9]+", b.lower())
    if not words_a or not words_b:
        return False
    # Short replies are often legitimately similar ("Done.", "Opened."), so only
    # substantial answers are treated as repeats.
    if len(words_a) < 6 or len(words_b) < 6:
        return words_a == words_b

    overlap = len(set(words_a) & set(words_b))
    return overlap / max(len(set(words_a)), len(set(words_b))) >= 0.85


def _presentable(reply: str) -> str:
    """What actually reaches the user: no prompt scaffolding, never empty."""
    text = reply or ""
    cut = min(
        (text.index(marker) for marker in _SCAFFOLDING if marker in text),
        default=len(text),
    )
    if cut < len(text):
        log.warning("stripped prompt scaffolding from a reply at offset %d", cut)
    text = text[:cut].strip()
    return text or NOTHING_TO_SAY


# Answers that carry no meaning without the question they answer.
_AGREEMENT = re.compile(
    r"^\s*(?:yes|yeah|yep|yup|yup|sure|ok|okay|k|fine|go\s+ahead|do\s+it|please\s+do|"
    r"go\s+on|carry\s+on|proceed|confirm(?:ed)?|correct|right|exactly|affirmative|"
    r"haan|han|ji|theek\s+hai|bilkul)\b[\s.!,]*$",
    re.I,
)
_CHOICE = re.compile(
    r"^\s*(?:the\s+|play\s+the\s+|play\s+)?"
    r"(?:first|second|third|fourth|fifth|sixth|last|next|top|"
    r"1st|2nd|3rd|4th|5th|[1-9])"
    r"(?:\s+one|\s+song|\s+result|\s+video)?\b[\s.!,]*$",
    re.I,
)


def _resolve_followup(text: str, history: list[Message]) -> str:
    """Make a one-word answer carry the question it is answering.

    Observed, verbatim and twice over: Helios asked "The first song appears to be
    'Bairan'. Would you like me to play this song?", the user said "Yes.", and the next
    turn replied "I'm not sure which specific song you'd like me to play" — then asked
    the identical question again. The transcript was in the prompt the whole time; the
    model simply did not join the two, and no amount of asking it to will guarantee
    that it does. Restating the question inside the goal removes the need to join
    anything.

    The user's own words are what get recorded and shown; only the planner's goal is
    expanded.
    """
    stripped = text.strip()
    if not (_AGREEMENT.match(stripped) or _CHOICE.match(stripped)):
        return text

    # The most recent thing Helios asked, skipping this turn's own user message.
    for message in reversed(history[:-1]):
        if message.role != "assistant":
            continue
        asked = message.content.strip()
        if "?" not in asked:
            break  # the last thing it said was not a question; nothing to attach to
        question = asked[: asked.rindex("?") + 1]
        return (
            f'{stripped}\n\nThat is the user answering your previous message, which '
            f'was:\n"{question[-400:]}"\n\nAct on it now — do the thing you offered to '
            f"do. Do not ask the same question again, and do not say you are unsure "
            f"which item was meant: the answer above settles it."
        )
    return text


def _places() -> str:
    """The real folders on this machine, by name.

    Without these the model has no way to know where "my Documents" is, and it fills
    the gap with a placeholder — `C:\\Users\\YourUsername\\Documents` — which then
    fails to exist and takes the whole task down with it. Telling it the truth costs
    a few lines of prompt and removes the entire failure mode.
    """
    from pathlib import Path

    home = Path.home()
    known = {
        "Home": home,
        "Desktop": home / "Desktop",
        "Documents": home / "Documents",
        "Downloads": home / "Downloads",
        "Pictures": home / "Pictures",
        "Videos": home / "Videos",
        "Music": home / "Music",
    }
    lines = ["\n\nFolders on this machine — use these exact paths, never a placeholder:"]
    for name, path in known.items():
        if path.exists():
            lines.append(f"- {name}: {path}")

    try:
        from helios.config import Settings
        from helios.memory.vault import Vault

        vault = Vault.resolve(Settings.load().memory.vault_path)
        lines.append(f"- Obsidian memory vault: {vault.helios}")
    except Exception:
        pass
    return "\n".join(lines)


def _context_block(agents: dict[str, Agent]) -> str:
    import time

    health = agents.get("health")
    reading = getattr(health, "last_reading", None)
    if not reading:
        return _places()

    cpu = reading["cpu"]["percent"]
    mem = reading["memory"]
    alerts = reading.get("alerts", [])
    uptime = reading.get("uptime") or 0
    lines = [
        "\n\nCurrent machine state (live, from the Health Agent). Answer questions "
        "about any of this directly — it is already measured, so there is nothing to "
        "look up and no permission to ask for:",
        f"- Today is {time.strftime('%A %d %B %Y')}, local time {time.strftime('%H:%M')}",
        f"- CPU {cpu:.0f}%, health score {reading.get('score')}/100",
        f"- Memory {mem['percent']:.0f}% used "
        f"({mem['used'] / 1e9:.1f} GB of {mem['total'] / 1e9:.1f} GB, "
        f"{mem['available'] / 1e9:.1f} GB free)",
        f"- Uptime {uptime // 3600} hours {(uptime % 3600) // 60} minutes",
    ]
    # Free space in bytes, not just a percentage — "how much space is left" is a far
    # more common question than "what percentage is used".
    for disk in reading.get("disks", [])[:4]:
        lines.append(
            f"- Disk {disk['mount']} {disk['percent']:.0f}% used, "
            f"{disk['free'] / 1e9:.0f} GB free of {disk['total'] / 1e9:.0f} GB"
        )
    for gpu in reading.get("gpus", [])[:2]:
        lines.append(f"- GPU {gpu['name']}, {gpu['load']:.0f}% load, {gpu['temp']:.0f}°C")
    if alerts:
        lines.append("- Open alerts: " + "; ".join(a["title"] for a in alerts))

    return "\n".join(lines) + _places()


def _version() -> str:
    from helios import __version__

    return __version__


orchestrator = Orchestrator()
