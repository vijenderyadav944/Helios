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
            log.info("wake word listener active: '%s'", self.wake_word)
            while self._running:
                frame = await queue.get()
                samples = np.frombuffer(frame, dtype=np.int16)

                if not capturing:
                    preroll.append(frame)
                    scores = model.predict(samples)
                    score = max(scores.values()) if scores else 0.0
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


def _load_model(wake_word: str) -> Any:
    """Falls back to a bundled model when no custom 'hey helios' model is trained yet."""
    global _model_cache
    if _model_cache is not None:
        return _model_cache

    from openwakeword.model import Model

    from helios.config import data_dir

    custom = data_dir() / "wake" / f"{wake_word}.onnx"
    if custom.exists():
        _model_cache = Model(wakeword_models=[str(custom)], inference_framework="onnx")
    else:
        log.warning(
            "no custom model for '%s' at %s — using the bundled 'hey jarvis' model. "
            "Train a 'hey helios' model with openWakeWord's notebook to replace it.",
            wake_word,
            custom,
        )
        _model_cache = Model(wakeword_models=["hey_jarvis"], inference_framework="onnx")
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


def available() -> dict[str, Any]:
    try:
        _check_dependencies()
        return {"ready": True, "reason": "installed"}
    except WakeWordUnavailable as exc:
        return {"ready": False, "reason": str(exc)}
