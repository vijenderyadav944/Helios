"""Voice pipeline: audio in, intent out, speech back.

Two entry paths converge on the same flow:

  push-to-talk  — the HUD records while a key is held and posts the clip here
  wake word     — the on-device listener detects "Hey Helios" and captures the utterance

Both end at `handle_utterance`, which transcribes, publishes the transcript on the bus
for the orchestrator to act on, and speaks the reply.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
import uuid
from dataclasses import dataclass
from typing import Any

from helios.bus import bus
from helios.config import Settings
from helios.permissions import ActionRequest, permission_engine as engine
from helios.voice import stt, tts
from helios.voice.capture import CaptureUnavailable, capture_utterance
from helios.voice.consent import interpret
from helios.voice.speech import speakable

# Level 4 — disk format, credentials, boot config, remote execution. A misheard word
# must never carry one of these.
CRITICAL_LEVEL = 4
from helios.voice.wake import WakeWordListener, WakeWordUnavailable

log = logging.getLogger(__name__)


# Everything a wake phrase can be transcribed as, including what Whisper actually
# hears: "jarvis", "hey jarvis", "hey, jarvis!", and the Helios variants for when a
# custom model is trained. Matched only at the *start* of the transcript — "play the
# Jarvis soundtrack" is a real request and must survive intact.
_WAKE_PREFIX = re.compile(
    r"^[\s,.!?-]*"
    r"(?:hey|hi|hello|ok|okay|yo)?[\s,]*"
    r"(?:jarvis|helios|hey\s*jarvis|hey\s*helios)"
    r"[\s,.!?-]*",
    re.I,
)


def strip_wake_phrase(transcript: str) -> str | None:
    """The instruction that followed the wake word, or None if there wasn't one.

    None and "" mean different things to the caller: None is "woken, nothing said
    after", which should wait rather than guess; "" would be an empty transcript.
    """
    text = (transcript or "").strip()
    if not text:
        return None
    stripped = _WAKE_PREFIX.sub("", text, count=1).strip()
    if stripped == text:
        # No wake word in it at all — push-to-talk, or the trigger fell outside the
        # pre-roll. Take the whole thing as the command.
        return text
    return stripped or None


@dataclass(slots=True)
class VoiceResult:
    transcript: str
    engine: str
    model: str
    latency: float
    correlation_id: str


class VoicePipeline:
    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or Settings.load()
        self._listener: WakeWordListener | None = None
        self._capturing = False
        # Turns that began by voice. Approvals inside these are handled aloud; a turn
        # typed into the HUD still confirms there, where the user is already looking.
        self._voice_turns: set[str] = set()

    def reload(self, settings: Settings | None = None) -> None:
        self.settings = settings or Settings.load()

    # ---- wake word --------------------------------------------------------

    @property
    def listening(self) -> bool:
        return bool(self._listener and self._listener.running)

    async def start_listening(self) -> None:
        cfg = self.settings.voice
        if not cfg.enabled:
            raise WakeWordUnavailable("voice is disabled in settings")
        if self._listener is None:
            self._listener = WakeWordListener(
                wake_word=cfg.wake_word,
                threshold=cfg.wake_threshold,
                on_utterance=self.handle_utterance,
            )
        await self._listener.start()

    async def stop_listening(self) -> None:
        if self._listener:
            await self._listener.stop()

    # ---- the flow ---------------------------------------------------------

    async def transcribe(self, audio: bytes, correlation_id: str | None = None) -> VoiceResult:
        """Audio -> text, gated on the voice.listen capability so it lands in the audit log."""
        cfg = self.settings.voice
        correlation_id = correlation_id or uuid.uuid4().hex[:12]
        started = time.perf_counter()

        async def _run() -> stt.Transcript:
            return await stt.transcribe(
                audio,
                engine=cfg.stt_provider,
                model=cfg.stt_model,
                device=cfg.stt_device,
                language=cfg.stt_language,
            )

        result = await engine.execute(
            ActionRequest(
                capability="voice.listen",
                actor="voice",
                summary="Transcribe a spoken command",
                detail={"engine": cfg.stt_provider, "model": cfg.stt_model},
                correlation_id=correlation_id,
            ),
            _run,
        )

        latency = time.perf_counter() - started
        await bus.publish(
            "voice.transcript",
            {
                "text": result.text,
                "engine": result.engine,
                "model": result.model,
                "latency": round(latency, 3),
            },
            source="voice",
            correlation_id=correlation_id,
        )
        return VoiceResult(
            transcript=result.text,
            engine=result.engine,
            model=result.model,
            latency=latency,
            correlation_id=correlation_id,
        )

    async def speak(
        self, text: str, correlation_id: str | None = None, aloud: bool = False
    ) -> tts.Speech:
        """Synthesise a reply. `aloud` also plays it on this machine.

        The HUD plays its own audio, so it leaves `aloud` off — the sound should come
        from the device the user is sitting at, not from whatever is running the
        daemon. The wake-word path sets it, because there is no browser there.
        """
        cfg = self.settings.voice
        text = speakable(text) or text

        async def _run() -> tts.Speech:
            return await tts.synthesize(
                text,
                engine=cfg.tts_provider,
                voice=cfg.tts_voice,
                speed=cfg.tts_speed,
            )

        speech = await engine.execute(
            ActionRequest(
                capability="voice.speak",
                actor="voice",
                summary=f"Speak: {text[:80]}",
                detail={"engine": cfg.tts_provider, "voice": cfg.tts_voice},
                correlation_id=correlation_id,
            ),
            _run,
        )
        await bus.publish(
            "voice.speaking",
            {"text": text, "engine": speech.engine, "voice": speech.voice},
            source="voice",
            correlation_id=correlation_id,
        )
        if aloud:
            await tts.play(speech)
        return speech

    async def warm(self) -> None:
        """Load the speech-to-text model in the background.

        Downloading a Whisper model takes minutes the first time. Doing that on the
        user's first press of the key looks exactly like a hang, so it happens at
        startup instead, before anyone is waiting on it.
        """
        cfg = self.settings.voice
        if not cfg.enabled or cfg.stt_provider != "faster_whisper":
            return
        try:
            await asyncio.to_thread(
                stt._load_faster_whisper, cfg.stt_model, cfg.stt_device
            )
            log.info(
                "speech-to-text ready: %s on %s", cfg.stt_model, stt.active_device()
            )
        except Exception as exc:
            log.info("could not pre-load the speech model: %s", exc)

    async def listen_once(self) -> VoiceResult | None:
        """Open the mic, record one utterance, act on it, and answer aloud.

        This is what the global hotkey runs. It deliberately does not depend on the HUD
        being open — the whole point is being able to ask for something while looking at
        something else entirely.
        """
        if self._capturing:
            # A second press while already listening means "stop", not "listen twice".
            log.info("already listening; ignoring the repeat press")
            return None

        self._capturing = True
        try:
            audio = await capture_utterance()
        except CaptureUnavailable as exc:
            await bus.publish("voice.error", {"error": str(exc)}, source="voice")
            log.warning("could not capture audio: %s", exc)
            return None
        finally:
            self._capturing = False

        if audio is None:
            await bus.publish("voice.empty", {"reason": "nothing said"}, source="voice")
            return None

        return await self.handle_utterance(audio)

    @property
    def capturing(self) -> bool:
        return self._capturing

    # ---- spoken approval --------------------------------------------------

    def is_voice_turn(self, correlation_id: str | None) -> bool:
        return bool(correlation_id) and correlation_id in self._voice_turns

    def end_voice_turn(self, correlation_id: str | None) -> None:
        self._voice_turns.discard(correlation_id or "")


    async def confirm_aloud(self, question: str, *, retries: int = 1) -> bool | None:
        """Ask a yes/no question out loud and listen for the answer.

        Returns None when the answer was not clear enough to act on. Callers must treat
        that as a refusal — an assistant that hears "no, wait" as consent is worse than
        one that makes you repeat yourself.
        """
        for attempt in range(retries + 1):
            await self.speak(question, aloud=True)
            # A short window: this is a yes or a no, not an instruction.
            audio = await capture_utterance(max_seconds=7.0, trailing_silence_ms=700)
            if audio is None:
                question = "I did not catch that. Yes or no?"
                continue

            heard = await stt.transcribe(
                audio,
                engine=self.settings.voice.stt_provider,
                model=self.settings.voice.stt_model,
                device=self.settings.voice.stt_device,
            )
            answer = interpret(heard.text)
            await bus.publish(
                "voice.consent",
                {"heard": heard.text, "answer": answer},
                source="voice",
            )
            if answer is not None:
                return answer
            if attempt < retries:
                question = f"Sorry, I heard '{heard.text[:40]}'. Yes or no?"

        return None

    async def confirm_permission(self, prompt: dict[str, Any]) -> None:
        """Handle a permission prompt by voice, when the turn began by voice."""
        from helios.permissions import permission_engine as engine

        level = int(prompt.get("level", 0))
        summary = str(prompt.get("summary") or "this action")

        if level >= CRITICAL_LEVEL:
            # Disk formatting, credential changes, remote execution. Rare, drastic, and
            # worth the walk to the screen — a misheard word must not carry these.
            await self.speak(
                f"{summary}. That is a critical action, so please approve it in the "
                f"Helios window.",
                aloud=True,
            )
            return

        answer = await self.confirm_aloud(f"{summary}. Shall I go ahead?")
        engine.resolve(str(prompt["requestId"]), bool(answer))
        if answer is None:
            await self.speak("I did not get a clear answer, so I have not done it.", aloud=True)
        elif not answer:
            await self.speak("Left it alone.", aloud=True)

    async def confirm_plan(self, plan: dict[str, Any]) -> None:
        """Read a plan aloud and take a spoken decision on the whole thing."""
        from helios.orchestrator import orchestrator

        planner = orchestrator.agents.get("planner")
        if planner is None:
            return

        steps = plan.get("steps") or []
        spoken_steps = ". ".join(
            speakable(str(step.get("summary", ""))) for step in steps[:4]
        )
        more = f", and {len(steps) - 4} more steps" if len(steps) > 4 else ""
        answer = await self.confirm_aloud(
            f"I plan to: {spoken_steps}{more}. Shall I go ahead?"
        )

        planner.resolve(str(plan["id"]), bool(answer))
        if not answer:
            await self.speak("Cancelled. Nothing was changed.", aloud=True)

    async def handle_utterance(self, audio: bytes) -> VoiceResult | None:
        """Wake-word path: transcribe and hand the text to the orchestrator."""
        result = await self.transcribe(audio)

        # The capture starts a moment *before* the trigger, so that "Hey Jarvis, play
        # something" arrives as one sentence. The cost is that the wake word is inside
        # the transcript, and saying only the wake word leaves nothing else — which is
        # how "Hey Jarvis" with no follow-up became a command and Helios went off and
        # searched Spotify for "Jarvis".
        command = strip_wake_phrase(result.transcript)
        if not command:
            await bus.publish(
                "voice.awaiting",
                {"heard": result.transcript.strip(), "wakeWord": self.settings.voice.wake_word},
                source="voice",
                correlation_id=result.correlation_id,
            )
            log.info("woken by %r with no command after it — waiting", result.transcript.strip())
            return None

        result.transcript = command
        if not command.strip():
            await bus.publish("voice.empty", {}, source="voice")
            return None
        self._voice_turns.add(result.correlation_id)
        await bus.publish(
            "command.received",
            # Spoken commands are answered aloud — that is the whole point of having
            # said them rather than typed them.
            {"text": result.transcript, "origin": "voice", "speak": True},
            source="voice",
            correlation_id=result.correlation_id,
        )
        return result

    # ---- introspection ----------------------------------------------------

    def status(self) -> dict[str, object]:
        cfg = self.settings.voice
        from helios.voice import wake

        wake_state = wake.available(cfg.wake_word)
        return {
            "enabled": cfg.enabled,
            "listening": self.listening,
            "wakeWordEnabled": cfg.wake_word_enabled,
            "wakeWord": cfg.wake_word,
            # What the user must actually say. Showing the configured name alone is how
            # someone ends up repeating "Hey Helios" at a listener trained on
            # "Hey Jarvis" and concluding the feature is broken.
            "wakePhrase": wake_state.get("phrase"),
            "wakeReady": wake_state.get("ready", False),
            "wakeReason": wake_state.get("reason", ""),
            # A muted microphone defeats the wake word, push-to-talk and everything
            # else at once, and is invisible from any other reading.
            "microphone": wake.microphone_state(),
            "pushToTalk": cfg.push_to_talk,
            "stt": {"provider": cfg.stt_provider, "model": cfg.stt_model},
            "tts": {"provider": cfg.tts_provider, "voice": cfg.tts_voice, "speed": cfg.tts_speed},
            "engines": {
                "stt": stt.available(),
                "tts": tts.available(),
                "wake": wake_state,
            },
        }


pipeline = VoicePipeline()
