"""Memory Agent — keeps the vault current and answers recall.

Conversation turns are written to the vault as they happen, so memory survives a crash
rather than living in a buffer that gets flushed on a clean exit that may never come.

Embedding respects the privacy tier: a note marked `privacy: private` is only ever sent
to an on-device embedding provider. If none is connected, that note simply stays
keyword-searchable rather than quietly going to a cloud endpoint.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any

from helios.agents.base import BY_ID, Agent, AgentSpec, AgentState
from helios.bus import Event, bus
from helios.config import Settings
from helios.memory.index import Hit, MemoryIndex
from helios.memory.vault import Note, NoteType, Vault
from helios.permissions import ActionRequest, permission_engine as engine
from helios.providers import ProviderError, RouterError, model_router as router

log = logging.getLogger(__name__)

EMBED_BATCH = 16


@dataclass
class MemoryAgent(Agent):
    spec: AgentSpec = field(default_factory=lambda: BY_ID["memory"])
    interval: float = 20.0
    subscriptions: tuple[str, ...] = ("conversation.turn",)

    settings: Settings = field(default_factory=Settings.load)
    vault: Vault = field(init=False)
    index: MemoryIndex = field(init=False)
    _embedding_available: bool = field(default=True, init=False)

    async def on_start(self) -> None:
        self.vault = Vault.resolve(self.settings.memory.vault_path)
        self.vault.ensure()
        self.index = MemoryIndex(self.vault)

        stats = await asyncio.to_thread(self.index.sync)
        log.info(
            "memory vault at %s — %d notes indexed", self.vault.helios, stats["total"]
        )
        await bus.publish(
            "memory.ready",
            {"vault": str(self.vault.root), "folder": str(self.vault.helios), **stats},
            source="memory",
        )

    async def on_stop(self) -> None:
        await asyncio.to_thread(self.index.close)

    # ---- upkeep -----------------------------------------------------------

    async def tick(self) -> None:
        changes = await asyncio.to_thread(self.index.sync)
        if changes["added"] or changes["updated"] or changes["removed"]:
            # A change here usually means the user edited a note in Obsidian.
            await bus.publish("memory.changed", changes, source="memory")
        await self._embed_pending()

    async def _embed_pending(self) -> None:
        if not self._embedding_available:
            return
        pending = await asyncio.to_thread(self.index.unembedded, EMBED_BATCH)
        if not pending:
            return

        # Private notes are embedded separately and only on-device. Batching them with
        # public notes would mean one cloud call carrying both.
        public = [(i, t, b) for i, t, b, private in pending if not private]
        private = [(i, t, b) for i, t, b, private in pending if private]

        for group, is_private in ((public, False), (private, True)):
            if not group:
                continue
            texts = [f"{title}\n\n{body}" for _, title, body in group]
            try:
                vectors, route = await router.embed(texts, private=is_private)
            except (RouterError, ProviderError) as exc:
                if is_private:
                    log.debug("no on-device embedder for private notes: %s", exc)
                    continue
                # No usable embedding provider — stop asking every tick. Keyword search
                # keeps working; reconnecting a provider clears this via routing.changed.
                self._embedding_available = False
                log.info("semantic memory search is off: %s", exc)
                return
            except Exception:
                log.exception("embedding failed unexpectedly")
                return

            for (note_id, _, _), vector in zip(group, vectors, strict=False):
                await asyncio.to_thread(
                    self.index.store_embedding, note_id, vector, f"{route.provider}:{route.model}"
                )

    async def handle(self, event: Event) -> None:
        if event.topic == "conversation.turn":
            role = event.payload.get("role")
            text = str(event.payload.get("text") or "")
            if role in {"user", "assistant"} and text.strip():
                await asyncio.to_thread(
                    self.vault.append_conversation, role, text, event.ts
                )

    # ---- api --------------------------------------------------------------

    async def recall(
        self, query: str, limit: int = 6, include_private: bool = True
    ) -> list[Hit]:
        """Search memory. Gated on memory.read so recall shows in the audit log."""

        async def _run() -> list[Hit]:
            vector: list[float] | None = None
            if self._embedding_available:
                try:
                    vectors, _ = await router.embed([query], private=not include_private)
                    vector = vectors[0]
                except Exception:
                    vector = None
            return await asyncio.to_thread(
                self.index.hybrid, query, vector, limit, include_private
            )

        await self.working(f"Recall: {query[:60]}")
        try:
            return await engine.execute(
                ActionRequest(
                    capability="memory.read",
                    actor="memory",
                    summary=f"Search memory for: {query[:60]}",
                ),
                _run,
            )
        finally:
            await self.set_state(AgentState.IDLE)

    async def remember(
        self,
        *,
        title: str,
        body: str,
        note_type: NoteType = "fact",
        privacy: str = "normal",
        tags: list[str] | None = None,
        append: bool = False,
    ) -> Note:
        async def _run() -> Note:
            return await asyncio.to_thread(
                self.vault.upsert,
                title=title,
                body=body,
                note_type=note_type,
                privacy=privacy,
                tags=tags,
                append=append,
            )

        note = await engine.execute(
            ActionRequest(
                capability="memory.write",
                actor="memory",
                summary=f"Remember '{title}' in {note_type}s",
                detail={"privacy": privacy},
                undo=lambda: asyncio.to_thread(self.vault.delete, _id_of(title, note_type, self.vault)),
            ),
            _run,
        )
        await asyncio.to_thread(self.index.sync)
        await bus.publish(
            "memory.stored",
            {"title": note.title, "type": note.type, "privacy": note.privacy},
            source="memory",
        )
        return note

    async def forget(self, note_id: str) -> bool:
        removed = await asyncio.to_thread(self.vault.delete, note_id)
        if removed:
            await asyncio.to_thread(self.index.sync)
            await bus.publish("memory.forgotten", {"id": note_id}, source="memory")
        return removed

    async def note_working_state(self, goal: str, outcome: str) -> None:
        """Record what was just attempted, and how it went.

        Kept in the vault rather than in memory so it survives a restart and so the
        user can read it. This is what the next turn reads back to know that "it" is
        the browser opened two minutes ago.
        """
        if not self.settings.memory.remember_conversations:
            return

        # Only things that were *done* belong here. This note is read back into the
        # next prompt to resolve "it" and "that", so anything written to it is treated
        # as established fact on every later turn — including a hallucination. That is
        # not hypothetical: a mis-transcribed wake word produced "I searched Spotify
        # for Jarvis", the claim was recorded here, recalled, repeated, and recorded
        # again, and it survived a daemon restart, an index rebuild and a vault scrub
        # because each turn wrote it back. Chat has no actions to refer to, so it has
        # no business in the working context.
        if not _describes_work(outcome):
            log.debug("not recording conversational reply as working state")
            return

        entry = (
            f"**{time.strftime('%H:%M')}** — {goal.strip()}\n\n"
            f"{outcome.strip()[:600]}"
        )
        try:
            await asyncio.to_thread(
                self.vault.upsert,
                title=f"{time.strftime('%Y-%m-%d')} session",
                body=entry,
                note_type="conversation",
                tags=["session", "working-context"],
                append=True,
            )
        except Exception:
            log.exception("could not record working state")

    async def working_context(self, entries: int = 6) -> str:
        """The last few things done today, in order, for the planner to build on."""

        def _read() -> str:
            note = self.vault.find(f"{time.strftime('%Y-%m-%d')} session", "conversation")
            if note is None or not note.body.strip():
                return ""
            # Newest last: the model weights the end of the prompt most heavily, and
            # the most recent action is the one "it" and "that" usually refer to.
            blocks = [b.strip() for b in note.body.split("\n\n**") if b.strip()]
            recent = blocks[-entries:]
            return "\n\n".join(b if b.startswith("**") else f"**{b}" for b in recent)

        try:
            recent = await asyncio.to_thread(_read)
        except Exception:
            log.exception("could not read working context")
            return ""

        if not recent:
            return ""
        return (
            "\n\nEarlier in this session, most recent last. Use this to resolve "
            "'it', 'that' and 'there':\n" + recent
        )

    async def context_for(self, text: str, limit: int = 4) -> str:
        """Relevant memory, formatted for a system prompt.

        Private notes are excluded unless the request is already going somewhere
        on-device — this is the second place the tier boundary is enforced, because
        memory reaches the model through the prompt, not through the router's own
        privacy check.
        """
        try:
            allow_private = router.resolve("conversation").tier == 0
        except RouterError:
            allow_private = False

        try:
            hits = await asyncio.to_thread(
                self.index.hybrid, text, None, limit, allow_private
            )
        except Exception:
            log.exception("memory recall failed while building context")
            return ""

        if not hits:
            return ""

        lines = ["\n\nRelevant memory (from the user's vault):"]
        for hit in hits:
            lines.append(f"- [{hit.type}] {hit.title}: {hit.snippet}")
        return "\n".join(lines)

    def snapshot(self) -> dict[str, Any]:
        base = super().snapshot()
        try:
            base["memory"] = {**self.index.stats(), **self.vault.stats()}
            base["memory"]["semanticSearch"] = self._embedding_available
        except Exception:
            base["memory"] = {"error": "index unavailable"}
        return base


# Past-tense reports of something that happened on the machine. A reply that contains
# none of these is conversation, and conversation is already in the transcript.
_DID_SOMETHING = re.compile(
    r"\b(?:opened|launched|started|played|paused|stopped|closed|searched for|clicked|"
    r"typed|scrolled|created|wrote|saved|moved|renamed|deleted|installed|ran|executed|"
    r"read|listed|found|checked|set|copied|downloaded|sent|switched|"
    r"now playing|currently playing)\b",
    re.I,
)
# Even then, a bare refusal or an offer is not work.
_ONLY_TALK = re.compile(
    r"^\s*(?:i(?:'m| am)\s|hello|hi\b|hey\b|sure\b|of course|thank|you're welcome|"
    r"i can help|i'd be happy|what would you like|how can i)",
    re.I,
)


def _describes_work(outcome: str) -> bool:
    text = (outcome or "").strip()
    if not text or _ONLY_TALK.match(text):
        return False
    return bool(_DID_SOMETHING.search(text))


def _id_of(title: str, note_type: NoteType, vault: Vault) -> str:
    from helios.memory.vault import stable_id

    return stable_id(vault.path_for(note_type, title))
