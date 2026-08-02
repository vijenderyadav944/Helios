"""Recording a single spoken utterance from the microphone.

Shared by the wake word and the global hotkey, because both want the same thing: open
the mic, record until the person stops talking, hand back a WAV.

It stops on silence rather than on a key release. Holding a key to talk works when you
are already at the keyboard with the app in front of you; a hotkey pressed while you
are looking at something else should behave the way an assistant does — you press it,
you speak, it notices you have finished.

The microphone is opened for exactly the length of one utterance and closed immediately
afterwards, so the operating system's recording indicator is honest about when Helios
is listening.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from helios.bus import bus
from helios.voice.wake import SAMPLE_RATE, to_wav

log = logging.getLogger(__name__)

FRAME_SAMPLES = 1024
FRAME_MS = FRAME_SAMPLES / SAMPLE_RATE * 1000

# Someone who presses the key and then gathers their thoughts should not be cut off,
# but a silent room should not record forever either.
LEAD_IN_SECONDS = 4.0
TRAILING_SILENCE_MS = 900
MAX_SECONDS = 20.0

# Mean absolute amplitude below this counts as silence. Generous, because a hotkey is
# often pressed in a quiet room where the noise floor is genuinely low.
SILENCE_LEVEL = 480


class CaptureUnavailable(Exception):
    pass


def _check() -> Any:
    try:
        import numpy
        import sounddevice
    except ImportError as exc:
        raise CaptureUnavailable(
            "microphone capture needs sounddevice and numpy — "
            "run `pip install helios-core[voice]`"
        ) from exc
    return sounddevice, numpy


async def capture_utterance(
    *,
    max_seconds: float = MAX_SECONDS,
    trailing_silence_ms: int = TRAILING_SILENCE_MS,
    announce: bool = True,
) -> bytes | None:
    """Record until the speaker stops. Returns a WAV, or None if nothing was said."""
    sounddevice, numpy = _check()

    loop = asyncio.get_running_loop()
    queue: asyncio.Queue[bytes] = asyncio.Queue(maxsize=128)

    def callback(indata, frames, time_info, status) -> None:  # noqa: ANN001
        if status:
            log.debug("capture status: %s", status)
        try:
            loop.call_soon_threadsafe(queue.put_nowait, bytes(indata))
        except asyncio.QueueFull:
            pass  # dropping a frame beats lagging behind live audio

    frames: list[bytes] = []
    heard_speech = False
    silent_ms = 0.0
    elapsed = 0.0

    if announce:
        await bus.publish("voice.capture.started", {}, source="voice")

    try:
        with sounddevice.RawInputStream(
            samplerate=SAMPLE_RATE,
            blocksize=FRAME_SAMPLES,
            dtype="int16",
            channels=1,
            callback=callback,
        ):
            while elapsed < max_seconds:
                try:
                    frame = await asyncio.wait_for(queue.get(), timeout=1.0)
                except TimeoutError:
                    break  # the device stopped delivering; do not hang on it

                frames.append(frame)
                elapsed += FRAME_MS / 1000

                level = float(numpy.abs(numpy.frombuffer(frame, dtype=numpy.int16)).mean())
                if level > SILENCE_LEVEL:
                    heard_speech = True
                    silent_ms = 0.0
                else:
                    silent_ms += FRAME_MS

                if heard_speech:
                    if silent_ms >= trailing_silence_ms:
                        break
                elif elapsed >= LEAD_IN_SECONDS:
                    # Key pressed, nothing said. Give up rather than record the room.
                    break
    except Exception as exc:
        raise CaptureUnavailable(f"could not open the microphone: {exc}") from exc
    finally:
        if announce:
            await bus.publish("voice.capture.stopped", {}, source="voice")

    if not heard_speech or not frames:
        return None
    return to_wav(b"".join(frames))


def available() -> dict[str, Any]:
    try:
        _check()
        return {"ready": True, "reason": "microphone available"}
    except CaptureUnavailable as exc:
        return {"ready": False, "reason": str(exc)}
