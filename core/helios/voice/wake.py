"""Offline wake word detection.

Always-on microphone access is the single most invasive thing this product can do, so
it is opt-in, it runs entirely on-device via openWakeWord, and the HUD shows an
unmissable indicator whenever the listener is running. Audio is held in a rolling
in-memory buffer and never written to disk.
"""

from __future__ import annotations

import asyncio
import logging
from collections import deque
from typing import Any

from helios.bus import bus

log = logging.getLogger(__name__)

SAMPLE_RATE = 16_000
FRAME_SAMPLES = 1280  # 80 ms — openWakeWord's expected chunk size

# How much audio before and after the trigger is kept for the utterance that follows.
PREROLL_FRAMES = 12  # ~1s
SILENCE_FRAMES_TO_END = 12  # ~1s of quiet ends the utterance
MAX_UTTERANCE_FRAMES = 250  # ~20s hard stop


class WakeWordUnavailable(Exception):
    pass


class WakeWordListener:
    """Runs openWakeWord over the default input device until stopped."""

    def __init__(
        self,
        wake_word: str = "hey_helios",
        threshold: float = 0.6,
        on_utterance: Any = None,
    ) -> None:
        self.wake_word = wake_word
        self.threshold = threshold
        self.on_utterance = on_utterance
        self._task: asyncio.Task[None] | None = None
        self._running = False

    @property
    def running(self) -> bool:
        return self._running

    async def start(self) -> None:
        if self._running:
            return
        _check_dependencies()
        self._running = True
        self._task = asyncio.create_task(self._run(), name="wake-word")
        await bus.publish("voice.listening", {"wakeWord": self.wake_word, "active": True})

    async def stop(self) -> None:
        self._running = False
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        await bus.publish("voice.listening", {"wakeWord": self.wake_word, "active": False})

    async def _run(self) -> None:
        import numpy as np
        import sounddevice as sd
        from openwakeword.model import Model

        model = _load_model(self.wake_word)
        queue: asyncio.Queue[bytes] = asyncio.Queue(maxsize=64)
        loop = asyncio.get_running_loop()

        def callback(indata: Any, frames: int, time_info: Any, status: Any) -> None:
            if status:
                log.debug("audio input status: %s", status)
            try:
                loop.call_soon_threadsafe(queue.put_nowait, bytes(indata))
            except asyncio.QueueFull:
                pass  # drop rather than lag behind live audio

        preroll: deque[bytes] = deque(maxlen=PREROLL_FRAMES)
        capturing = False
        utterance: list[bytes] = []
        quiet = 0

        with sd.RawInputStream(
            samplerate=SAMPLE_RATE,
            blocksize=FRAME_SAMPLES,
            dtype="int16",
            channels=1,
            callback=callback,
        ):
            log.info(
                "wake word listener active, matching %r", active_phrase(self.wake_word)
            )
            # Deliberately *not* microphone_state() here: this loop already holds the
            # input stream, and opening a second one to measure it returns silence on
            # Windows regardless of the real signal. Measuring the frames we are
            # already receiving is both accurate and free. (Learned the hard way —
            # the second-stream reading said "muted" while push-to-talk worked fine.)
            heard_anything = False
            frames_seen = 0
            loudest = 0.0
            best_score = 0.0
            while self._running:
                frame = await queue.get()
                samples = np.frombuffer(frame, dtype=np.int16)

                if not capturing:
                    preroll.append(frame)
                    scores = model.predict(samples)
                    score = max(scores.values()) if scores else 0.0

                    # Health from the stream we already have. Roughly every 12 seconds
                    # report the loudest frame and the best score seen, so "it is not
                    # working" can be answered with numbers instead of guesses.
                    frames_seen += 1
                    loudest = max(loudest, float(np.sqrt(np.mean(samples.astype(np.float64) ** 2))))
                    best_score = max(best_score, score)
                    if frames_seen % 150 == 0:
                        if loudest >= SILENCE_RMS:
                            heard_anything = True
                        log.info(
                            "wake listener: loudest frame %.0f rms, best score %.3f "
                            "(threshold %.2f) over the last %d frames%s",
                            loudest, best_score, self.threshold, 150,
                            "" if heard_anything else " — no audio above the noise floor",
                        )
                        loudest = 0.0
                        best_score = 0.0

                    if score >= self.threshold:
                        await bus.publish(
                            "voice.wake",
                            {"wakeWord": self.wake_word, "confidence": round(score, 3)},
                        )
                        capturing = True
                        utterance = list(preroll)
                        quiet = 0
                        model.reset()
                    continue

                utterance.append(frame)
                if _is_quiet(samples):
                    quiet += 1
                else:
                    quiet = 0

                if quiet >= SILENCE_FRAMES_TO_END or len(utterance) >= MAX_UTTERANCE_FRAMES:
                    capturing = False
                    audio = to_wav(b"".join(utterance))
                    utterance = []
                    preroll.clear()
                    if self.on_utterance:
                        asyncio.create_task(self.on_utterance(audio))


def _is_quiet(samples: Any, threshold: int = 500) -> bool:
    import numpy as np

    return bool(np.abs(samples).mean() < threshold)


_model_cache: Any = None

# openWakeWord ships no "hey helios" model and there is no way to make one at runtime —
# it needs training. Until a custom model is dropped in, the phrase that actually works
# is this one, and saying so out loud is the whole point: a user told the wake word is
# "hey_helios" will say "Hey Helios" forever and never once be heard.
FALLBACK_MODEL = "hey_jarvis"
FALLBACK_PHRASE = "Hey Jarvis"


def _model_dir() -> Any:
    import openwakeword
    from pathlib import Path

    return Path(openwakeword.__file__).parent / "resources" / "models"


def _models_present() -> bool:
    return any(_model_dir().glob("*.onnx"))


def ensure_models(*, timeout: float = 300.0) -> bool:
    """Fetch the pretrained models if they are not on disk yet.

    A fresh install ships none of them, so the very first `Model(...)` raises
    NO_SUCHFILE and the wake word silently never works — while `available()` cheerfully
    reported "installed" because the *packages* imported.
    """
    if _models_present():
        return True
    try:
        import openwakeword.utils

        log.info("downloading wake-word models (about 8 MB, once)")
        openwakeword.utils.download_models()
    except Exception as exc:
        log.warning("could not download the wake-word models: %s", exc)
        return False
    return _models_present()


def custom_model_path(wake_word: str) -> Any:
    from helios.config import data_dir

    return data_dir() / "wake" / f"{wake_word}.onnx"


def active_phrase(wake_word: str) -> str:
    """The words a user must actually say for this to trigger."""
    if custom_model_path(wake_word).exists():
        return wake_word.replace("_", " ").title()
    return FALLBACK_PHRASE


def _load_model(wake_word: str) -> Any:
    """Falls back to a bundled model when no custom 'hey helios' model is trained yet."""
    global _model_cache
    if _model_cache is not None:
        return _model_cache

    from openwakeword.model import Model

    ensure_models()

    custom = custom_model_path(wake_word)
    if custom.exists():
        _model_cache = Model(wakeword_models=[str(custom)], inference_framework="onnx")
    else:
        log.warning(
            "no custom model for '%s' at %s — listening for %r instead. Saying "
            "'Hey Helios' will not trigger anything until a model is trained.",
            wake_word,
            custom,
            FALLBACK_PHRASE,
        )
        _model_cache = Model(
            wakeword_models=[FALLBACK_MODEL], inference_framework="onnx"
        )
    return _model_cache


def _check_dependencies() -> None:
    missing = []
    for module, hint in (
        ("openwakeword", "openwakeword"),
        ("sounddevice", "sounddevice"),
        ("numpy", "numpy"),
    ):
        try:
            __import__(module)
        except ImportError:
            missing.append(hint)
    if missing:
        raise WakeWordUnavailable(
            "wake word needs " + ", ".join(missing) + " — run `pip install helios-core[voice]`"
        )


def to_wav(pcm: bytes, sample_rate: int = SAMPLE_RATE) -> bytes:
    """Wrap raw 16-bit mono PCM in a WAV container for the transcriber."""
    import io
    import wave

    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(pcm)
    return buffer.getvalue()


# Below this, a recording is indistinguishable from a muted input. A live room mic
# idles well above it even in silence; a muted one sits at single digits.
SILENCE_RMS = 20.0


def microphone_signal(seconds: float = 0.6) -> float | None:
    """Root-mean-square level of the default input. None if it cannot be opened.

    Worth the third of a second it costs: a muted microphone is invisible from every
    other angle. openWakeWord runs happily on silence, scores nothing, and the status
    goes on saying "listening" — which is exactly how a wake word that could never fire
    looked perfectly healthy.
    """
    try:
        import numpy as np
        import sounddevice as sd
    except ImportError:
        return None
    try:
        recording = sd.rec(
            int(seconds * SAMPLE_RATE), samplerate=SAMPLE_RATE, channels=1, dtype="int16"
        )
        sd.wait()
    except Exception as exc:
        log.debug("could not sample the microphone: %s", exc)
        return None
    return float(np.sqrt(np.mean(recording.astype(np.float64) ** 2)))


def microphone_state() -> dict[str, Any]:
    level = microphone_signal()
    if level is None:
        return {"ok": False, "level": None, "reason": "no usable input device"}
    if level < SILENCE_RMS:
        return {
            "ok": False,
            "level": round(level, 1),
            "reason": (
                "the microphone is producing silence — it is muted or turned down. "
                "Check the mic-mute key on your keyboard and the input level in "
                "Windows sound settings. Nothing spoken can be heard until it is on."
            ),
        }
    return {"ok": True, "level": round(level, 1), "reason": "microphone is picking up audio"}


def available(wake_word: str = "hey_helios") -> dict[str, Any]:
    """Whether the wake word can actually fire, and what to say to fire it.

    "installed" used to mean only that the imports worked. With no model files on disk
    that is a lie the user pays for in silence: the toggle looks healthy, the status
    says ready, and nothing ever responds.
    """
    try:
        _check_dependencies()
    except WakeWordUnavailable as exc:
        return {"ready": False, "reason": str(exc)}

    if not _models_present() and not ensure_models():
        return {
            "ready": False,
            "reason": "the wake-word models are not downloaded and could not be fetched",
        }

    custom = custom_model_path(wake_word)
    phrase = active_phrase(wake_word)
    if custom.exists():
        return {"ready": True, "phrase": phrase, "reason": f"say '{phrase}'"}
    return {
        "ready": True,
        "phrase": phrase,
        "custom": False,
        # The single most useful sentence this API can return, given the user has been
        # saying the wrong words at their microphone.
        "reason": (
            f"say '{phrase}' — openWakeWord has no 'Hey Helios' model, so that phrase "
            f"is what listens. Train one and drop it at {custom} to change it."
        ),
    }
