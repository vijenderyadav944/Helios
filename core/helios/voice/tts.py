"""Text to speech — the voice Helios answers in.

Piper is the default: fully offline, fast enough to start speaking before a sentence
finishes generating, and permissively licensed. Windows SAPI is the always-there
fallback so Helios can talk on a fresh install with nothing downloaded.

Returns audio bytes rather than playing them, so the same call serves the desktop HUD,
the WebSocket stream and a paired phone.
"""

from __future__ import annotations

import asyncio
import logging
import shutil
import sys
from dataclasses import dataclass
from typing import Any

import httpx

from helios.config import data_dir, get_secret

log = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class TTSEngine:
    id: str
    name: str
    tier: int
    secret_id: str | None
    fmt: str  # wav | mp3
    voices: tuple[str, ...] = ()
    default_voice: str = ""
    note: str = ""


TTS_ENGINES: dict[str, TTSEngine] = {
    e.id: e
    for e in [
        TTSEngine(
            id="piper",
            name="Piper (local)",
            tier=0,
            secret_id=None,
            fmt="wav",
            voices=(
                "en_US-lessac-medium",
                "en_US-amy-medium",
                "en_US-ryan-high",
                "en_GB-alba-medium",
                "en_GB-northern_english_male-medium",
            ),
            default_voice="en_US-lessac-medium",
            note="Offline neural voices. Models download once into the Helios data folder.",
        ),
        TTSEngine(
            id="kokoro",
            name="Kokoro (local)",
            tier=0,
            secret_id=None,
            fmt="wav",
            voices=("af_heart", "af_bella", "am_michael", "bf_emma", "bm_george"),
            default_voice="af_heart",
            note="Higher quality than Piper, heavier to run. Apache 2.0.",
        ),
        TTSEngine(
            id="sapi",
            name="Windows Speech (local)",
            tier=0,
            secret_id=None,
            fmt="wav",
            default_voice="default",
            note="Built into Windows. Always available, lowest quality.",
        ),
        TTSEngine(
            id="edge",
            name="Edge Neural Voices",
            tier=2,
            secret_id=None,
            fmt="mp3",
            voices=(
                "en-US-AriaNeural",
                "en-US-GuyNeural",
                "en-US-JennyNeural",
                "en-GB-RyanNeural",
                "en-IN-NeerjaNeural",
                "en-IN-PrabhatNeural",
            ),
            default_voice="en-US-AriaNeural",
            note="Free, no account, very good quality — but audio is synthesised in the cloud.",
        ),
        TTSEngine(
            id="openai",
            name="OpenAI",
            tier=2,
            secret_id="openai",
            fmt="mp3",
            voices=("alloy", "echo", "fable", "onyx", "nova", "shimmer", "sage"),
            default_voice="sage",
        ),
        TTSEngine(
            id="elevenlabs",
            name="ElevenLabs",
            tier=2,
            secret_id="elevenlabs",
            fmt="mp3",
            default_voice="21m00Tcm4TlvDq8ikWAM",
            note="Best quality. Voice IDs come from your ElevenLabs library.",
        ),
        TTSEngine(
            id="deepgram",
            name="Deepgram Aura",
            tier=2,
            secret_id="deepgram",
            fmt="mp3",
            voices=("aura-2-thalia-en", "aura-2-orion-en", "aura-asteria-en"),
            default_voice="aura-2-thalia-en",
        ),
        TTSEngine(
            id="azure",
            name="Azure Speech",
            tier=2,
            secret_id="azure_speech",
            fmt="mp3",
            voices=("en-US-AvaMultilingualNeural", "en-US-AndrewNeural"),
            default_voice="en-US-AvaMultilingualNeural",
            note="Needs the region set in Settings -> Voice.",
        ),
    ]
}


@dataclass(slots=True)
class Speech:
    audio: bytes
    fmt: str
    engine: str
    voice: str


class TTSUnavailable(Exception):
    pass


async def play(speech: Speech) -> bool:
    """Play audio on the machine running the daemon.

    Only needed for the wake-word path, where there is no browser to play it — the HUD
    plays its own audio so the sound comes out of the device you are actually at.

    WAV only, deliberately: `winsound` is in the standard library and every local
    engine (Windows Speech, Piper, Kokoro) produces WAV, which is exactly the set you
    would run headless. Pulling in an MP3 decoder to cover cloud engines nobody uses
    without a screen is not worth the dependency.
    """
    if sys.platform != "win32" or speech.fmt != "wav":
        log.debug("no local playback for %s audio on this platform", speech.fmt)
        return False

    def _run() -> bool:
        import winsound

        try:
            winsound.PlaySound(speech.audio, winsound.SND_MEMORY)
            return True
        except Exception:
            log.exception("local audio playback failed")
            return False

    return await asyncio.to_thread(_run)


async def synthesize(
    text: str,
    *,
    engine: str = "piper",
    voice: str | None = None,
    speed: float = 1.0,
    extra: dict[str, Any] | None = None,
) -> Speech:
    spec = TTS_ENGINES.get(engine)
    if spec is None:
        raise TTSUnavailable(f"unknown text-to-speech engine '{engine}'")
    voice = voice or spec.default_voice
    text = text.strip()
    if not text:
        raise TTSUnavailable("nothing to speak")

    if engine == "piper":
        audio = await _piper(text, voice, speed)
    elif engine == "kokoro":
        audio = await _kokoro(text, voice, speed)
    elif engine == "sapi":
        audio = await _sapi(text, speed)
    elif engine == "edge":
        audio = await _edge(text, voice, speed)
    elif engine == "openai":
        audio = await _openai(text, voice, speed)
    elif engine == "elevenlabs":
        audio = await _elevenlabs(text, voice)
    elif engine == "deepgram":
        audio = await _deepgram(text, voice)
    elif engine == "azure":
        audio = await _azure(text, voice, (extra or {}).get("region", "eastus"))
    else:
        raise TTSUnavailable(f"engine '{engine}' has no implementation")

    return Speech(audio=audio, fmt=spec.fmt, engine=engine, voice=voice)


# --------------------------------------------------------------------------

_piper_voices: dict[str, Any] = {}


async def _piper(text: str, voice: str, speed: float) -> bytes:
    def _run() -> bytes:
        import io
        import wave

        try:
            from piper import PiperVoice
        except ImportError as exc:
            raise TTSUnavailable(
                "piper-tts is not installed — run `pip install helios-core[voice]`"
            ) from exc

        if voice not in _piper_voices:
            model = data_dir() / "voices" / f"{voice}.onnx"
            if not model.exists():
                raise TTSUnavailable(
                    f"voice model '{voice}' is not downloaded. Fetch it into "
                    f"{model.parent} from https://huggingface.co/rhasspy/piper-voices"
                )
            _piper_voices[voice] = PiperVoice.load(str(model))

        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as wav:
            _piper_voices[voice].synthesize(text, wav, length_scale=1.0 / max(speed, 0.1))
        return buffer.getvalue()

    return await asyncio.to_thread(_run)


async def _kokoro(text: str, voice: str, speed: float) -> bytes:
    def _run() -> bytes:
        import io
        import wave

        try:
            import numpy as np
            from kokoro import KPipeline
        except ImportError as exc:
            raise TTSUnavailable(
                "kokoro is not installed — run `pip install kokoro soundfile`"
            ) from exc

        pipeline = KPipeline(lang_code=voice[0])
        chunks = [audio for _, _, audio in pipeline(text, voice=voice, speed=speed)]
        samples = np.concatenate(chunks) if chunks else np.zeros(1, dtype=np.float32)
        pcm = (np.clip(samples, -1.0, 1.0) * 32767).astype(np.int16)

        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(24000)
            wav.writeframes(pcm.tobytes())
        return buffer.getvalue()

    return await asyncio.to_thread(_run)


async def _sapi(text: str, speed: float) -> bytes:
    """Drives the Windows speech API through PowerShell — no dependency to install."""
    import tempfile
    from pathlib import Path

    out = Path(tempfile.gettempdir()) / f"helios_tts_{abs(hash(text)) % 10**8}.wav"
    rate = max(-10, min(10, round((speed - 1.0) * 10)))
    script = (
        "Add-Type -AssemblyName System.Speech; "
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
        f"$s.Rate = {rate}; "
        f"$s.SetOutputToWaveFile('{out}'); "
        "$s.Speak([Console]::In.ReadToEnd()); "
        "$s.Dispose()"
    )
    proc = await asyncio.create_subprocess_exec(
        "powershell", "-NoProfile", "-NonInteractive", "-Command", script,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
    )
    _, err = await proc.communicate(text.encode("utf-8"))
    if proc.returncode != 0 or not out.exists():
        raise TTSUnavailable(f"Windows speech failed: {err.decode(errors='replace')[:200]}")
    try:
        return out.read_bytes()
    finally:
        out.unlink(missing_ok=True)


async def _edge(text: str, voice: str, speed: float) -> bytes:
    try:
        import edge_tts
    except ImportError as exc:
        raise TTSUnavailable("edge-tts is not installed — run `pip install edge-tts`") from exc

    pct = round((speed - 1.0) * 100)
    communicate = edge_tts.Communicate(text, voice, rate=f"{pct:+d}%")
    audio = bytearray()
    async for chunk in communicate.stream():
        if chunk["type"] == "audio":
            audio.extend(chunk["data"])
    if not audio:
        raise TTSUnavailable("Edge returned no audio")
    return bytes(audio)


async def _openai(text: str, voice: str, speed: float) -> bytes:
    key = _require_key("openai", "OpenAI")
    async with httpx.AsyncClient(timeout=httpx.Timeout(60.0)) as client:
        resp = await client.post(
            "https://api.openai.com/v1/audio/speech",
            headers={"Authorization": f"Bearer {key}"},
            json={
                "model": "gpt-4o-mini-tts",
                "input": text,
                "voice": voice,
                "speed": speed,
                "response_format": "mp3",
            },
        )
        _check(resp, "OpenAI")
        return resp.content


async def _elevenlabs(text: str, voice: str) -> bytes:
    key = _require_key("elevenlabs", "ElevenLabs")
    async with httpx.AsyncClient(timeout=httpx.Timeout(60.0)) as client:
        resp = await client.post(
            f"https://api.elevenlabs.io/v1/text-to-speech/{voice}",
            headers={"xi-api-key": key},
            json={"text": text, "model_id": "eleven_turbo_v2_5"},
        )
        _check(resp, "ElevenLabs")
        return resp.content


async def _deepgram(text: str, voice: str) -> bytes:
    key = _require_key("deepgram", "Deepgram")
    async with httpx.AsyncClient(timeout=httpx.Timeout(60.0)) as client:
        resp = await client.post(
            "https://api.deepgram.com/v1/speak",
            headers={"Authorization": f"Token {key}"},
            params={"model": voice},
            json={"text": text},
        )
        _check(resp, "Deepgram")
        return resp.content


async def _azure(text: str, voice: str, region: str) -> bytes:
    key = _require_key("azure_speech", "Azure Speech")
    ssml = (
        f"<speak version='1.0' xml:lang='en-US'>"
        f"<voice name='{voice}'>{_escape(text)}</voice></speak>"
    )
    async with httpx.AsyncClient(timeout=httpx.Timeout(60.0)) as client:
        resp = await client.post(
            f"https://{region}.tts.speech.microsoft.com/cognitiveservices/v1",
            headers={
                "Ocp-Apim-Subscription-Key": key,
                "Content-Type": "application/ssml+xml",
                "X-Microsoft-OutputFormat": "audio-24khz-48kbitrate-mono-mp3",
            },
            content=ssml.encode("utf-8"),
        )
        _check(resp, "Azure Speech")
        return resp.content


def _escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _require_key(secret_id: str, name: str) -> str:
    key = get_secret(secret_id)
    if not key:
        raise TTSUnavailable(f"{name} needs an API key — connect it in Settings -> Voice")
    return key


def _check(resp: httpx.Response, name: str) -> None:
    if resp.status_code >= 400:
        raise TTSUnavailable(f"{name}: HTTP {resp.status_code} {resp.text[:200]}")


def available() -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for eid, spec in TTS_ENGINES.items():
        if eid == "piper":
            try:
                import piper  # noqa: F401

                installed = True
            except ImportError:
                installed = False
            downloaded = sorted(p.stem for p in (data_dir() / "voices").glob("*.onnx"))
            ready = installed and bool(downloaded)
            reason = (
                "ready"
                if ready
                else ("no voice models downloaded" if installed else "pip install helios-core[voice]")
            )
            voices = tuple(downloaded) or spec.voices
        elif eid == "kokoro":
            try:
                import kokoro  # noqa: F401

                ready, reason = True, "installed"
            except ImportError:
                ready, reason = False, "pip install kokoro soundfile"
            voices = spec.voices
        elif eid == "sapi":
            ready = shutil.which("powershell") is not None
            reason = "built into Windows" if ready else "PowerShell not found"
            voices = spec.voices
        elif eid == "edge":
            try:
                import edge_tts  # noqa: F401

                ready, reason = True, "no account needed"
            except ImportError:
                ready, reason = False, "pip install edge-tts"
            voices = spec.voices
        else:
            ready = bool(get_secret(spec.secret_id or eid))
            reason = "connected" if ready else "no API key"
            voices = spec.voices

        out[eid] = {
            "id": eid,
            "name": spec.name,
            "tier": spec.tier,
            "format": spec.fmt,
            "voices": list(voices),
            "defaultVoice": spec.default_voice,
            "note": spec.note,
            "ready": ready,
            "reason": reason,
        }
    return out
