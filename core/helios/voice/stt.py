"""Speech to text.

Local `faster-whisper` is the default and the only engine that needs no account. The
cloud engines exist because they are meaningfully faster or more accurate, and the user
may reasonably want that — but sending microphone audio off the machine is a real
decision, so every non-local engine is tier 2 and the UI says so.

Every engine is optional. A missing dependency reports itself rather than crashing the
daemon: `available()` tells the UI what can actually run right now.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import sys
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from helios.config import get_secret

log = logging.getLogger(__name__)

SAMPLE_RATE = 16_000

# Generous, because a first-run model download happens inside this call and can take
# minutes on a slow link. Still bounded: a request that never returns is worse than one
# that fails. The Voice Agent pre-warms the model at startup so this ceiling is only
# ever reached when something is genuinely wedged.
TRANSCRIBE_TIMEOUT = 300.0


@dataclass(frozen=True, slots=True)
class STTEngine:
    id: str
    name: str
    tier: int  # 0 = on-device
    secret_id: str | None  # keyring entry holding the API key
    models: tuple[str, ...] = ()
    default_model: str = ""
    note: str = ""


STT_ENGINES: dict[str, STTEngine] = {
    e.id: e
    for e in [
        STTEngine(
            id="faster_whisper",
            name="Whisper (local)",
            tier=0,
            secret_id=None,
            # The `.en` models are English-only and trained on largely American speech.
            # They mangle accented English and any non-English proper noun — "play the
            # fourth one" came back as "play the fourth winner's on", and Haryanvi song
            # titles were unrecognisable. The multilingual models are listed first and
            # one of them is the default; the `.en` variants stay available because they
            # are faster if you only ever speak plain English.
            models=(
                "base", "small", "medium", "large-v3-turbo", "large-v3", "distil-large-v3",
                "tiny", "tiny.en", "base.en", "small.en", "medium.en",
            ),
            # `base` and `base.en` are the same size, but measured on this machine the
            # multilingual one is both faster (1.05s vs 1.49s per clip on CPU) and more
            # accurate on names — base.en heard "fortuner song" as "4. fortunate song".
            # Step up to small or medium for heavier accents; they are markedly slower
            # on CPU (small ~3.3s) and want a GPU to feel immediate.
            default_model="base",
            note=(
                "Runs on device via CTranslate2. Uses the GPU when one is available. "
                "The multilingual models handle accents and non-English names far "
                "better than the .en variants; small and medium are more accurate "
                "again, but noticeably slower without a GPU."
            ),
        ),
        STTEngine(
            id="whisper_cpp",
            name="whisper.cpp server (local)",
            tier=0,
            secret_id=None,
            default_model="whisper-1",
            note="Point at a running whisper.cpp server on 127.0.0.1:8081.",
        ),
        STTEngine(
            id="groq",
            name="Groq Whisper",
            tier=2,
            secret_id="groq",
            models=("whisper-large-v3-turbo", "whisper-large-v3"),
            default_model="whisper-large-v3-turbo",
            note="Fastest cloud option by a wide margin.",
        ),
        STTEngine(
            id="openai",
            name="OpenAI",
            tier=2,
            secret_id="openai",
            models=("gpt-4o-transcribe", "gpt-4o-mini-transcribe", "whisper-1"),
            default_model="gpt-4o-mini-transcribe",
        ),
        STTEngine(
            id="deepgram",
            name="Deepgram",
            tier=2,
            secret_id="deepgram",
            models=("nova-3", "nova-2"),
            default_model="nova-3",
        ),
        STTEngine(
            id="elevenlabs",
            name="ElevenLabs Scribe",
            tier=2,
            secret_id="elevenlabs",
            models=("scribe_v1",),
            default_model="scribe_v1",
        ),
    ]
}


@dataclass(slots=True)
class Transcript:
    text: str
    engine: str
    model: str
    duration: float = 0.0
    language: str | None = None
    meta: dict[str, Any] = field(default_factory=dict)


class STTUnavailable(Exception):
    pass


# --------------------------------------------------------------------------


_whisper_model: Any = None
_whisper_key: tuple[str, str] | None = None
_cuda_blocked = False  # set once a GPU load has failed, so we stop retrying it

# Loading is slow (a first run downloads the model) and callers arrive concurrently —
# the startup warm-up and a user pressing the key, or two transcriptions at once.
# Without this they each build their own copy of a multi-gigabyte model.
_load_lock = threading.Lock()


_cuda_dlls_added = False


def _enable_bundled_cuda() -> list[str]:
    """Put the pip-installed CUDA libraries where Windows will actually look.

    The `nvidia-cublas-cu12` and `nvidia-cudnn-cu12` wheels drop their DLLs in
    `site-packages/nvidia/*/bin`, which is on no search path at all. PyTorch registers
    those directories itself; CTranslate2, which is what faster-whisper runs on, does
    not — so installing the wheels changes nothing and the loader goes on reporting
    "cublas64_12.dll is not found", advising you to install what you just installed.

    Returns the directories added, so callers can tell "no CUDA installed" apart from
    "CUDA installed but broken".
    """
    global _cuda_dlls_added
    if _cuda_dlls_added or os.name != "nt":
        return []

    root = Path(sys.prefix) / "Lib" / "site-packages" / "nvidia"
    added: list[str] = []
    for directory in sorted(root.glob("*/bin")):
        if any(directory.glob("*.dll")):
            try:
                os.add_dll_directory(str(directory))
            except (OSError, AttributeError):
                continue
            # CTranslate2 resolves some dependencies through PATH rather than the
            # per-directory table, so it needs both.
            os.environ["PATH"] = f"{directory}{os.pathsep}{os.environ.get('PATH', '')}"
            added.append(str(directory))

    _cuda_dlls_added = True
    if added:
        log.info("registered %d bundled CUDA directories", len(added))
    return added


def _load_faster_whisper(model: str, device: str) -> Any:
    """Loaded once and cached — model load is seconds, transcription is milliseconds."""
    global _whisper_model, _whisper_key, _cuda_blocked

    _enable_bundled_cuda()

    try:
        from faster_whisper import WhisperModel
    except ImportError as exc:
        raise STTUnavailable(
            "faster-whisper is not installed — run `pip install helios-core[voice]`"
        ) from exc

    with _load_lock:
        return _load_locked(WhisperModel, model, device)


def _load_locked(WhisperModel: Any, model: str, device: str) -> Any:
    global _whisper_model, _whisper_key, _cuda_blocked

    if device == "auto":
        device, compute = _pick_device()
    else:
        compute = "float16" if device == "cuda" else "int8"

    key = (model, device)
    # Re-checked inside the lock: whoever was ahead of us may have just loaded it.
    if _whisper_model is not None and _whisper_key == key:
        return _whisper_model

    log.info("loading whisper model %s on %s (%s)", model, device, compute)
    try:
        instance = WhisperModel(model, device=device, compute_type=compute)
        if device == "cuda":
            # CUDA initialises lazily: constructing the model succeeds even when
            # cuBLAS/cuDNN cannot be loaded, and it only blows up at the first matrix
            # multiply — mid-transcription, after which the context is wedged and
            # every later call hangs. So prove the GPU actually works, here, on a
            # throwaway buffer, while failing is still cheap and recoverable.
            _prove_device(instance)
    except Exception as exc:
        if device != "cuda":
            raise STTUnavailable(f"could not load Whisper model '{model}': {exc}") from exc

        _cuda_blocked = True
        log.warning(
            "GPU transcription unavailable (%s) — using CPU instead. %s",
            _short(exc),
            cuda_hint(),
        )
        device, compute = "cpu", "int8"
        try:
            instance = WhisperModel(model, device=device, compute_type=compute)
        except Exception as cpu_exc:
            raise STTUnavailable(
                f"could not load Whisper model '{model}' on CPU either: {cpu_exc}"
            ) from cpu_exc

    _whisper_model = instance
    _whisper_key = (model, device)
    return _whisper_model


def _prove_device(instance: Any) -> None:
    """Run one real inference so a lazily-initialised backend fails now, not later."""
    import io
    import wave

    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(SAMPLE_RATE)
        handle.writeframes(b"\x00\x00" * (SAMPLE_RATE // 5))  # 200 ms of silence
    buffer.seek(0)

    segments, _ = instance.transcribe(buffer, beam_size=1, vad_filter=False)
    # The generator is lazy — draining it is what forces the GPU work to happen.
    for _ in segments:
        break


# Whisper conditions its decoding on this text. It is not an instruction and not a
# filter — it just makes the words a user actually says at Helios more probable than
# their phonetic neighbours. Ordinals matter most: "the fourth one" is the single most
# common way to pick something off a results page, and it is what decoded worst.
COMMAND_VOCABULARY = (
    "Helios. Open Brave, Chrome, Edge, Firefox, Spotify, YouTube, VS Code, Explorer. "
    "Play the first one, the second one, the third one, the fourth one, the fifth one. "
    "Play the first song, the next song, the top result, that video, this one. "
    "Search for, scroll down, scroll up, click on, go back, pause, resume, stop, "
    "volume up, volume down, mute, skip, next, previous. "
    "Play Haryanvi songs, Punjabi songs, Hindi songs, Bollywood music, lofi beats."
)

def cuda_hint() -> str:
    """Advice that reflects what is actually on disk.

    Telling someone to install a package they already have is worse than saying
    nothing — it sends them round the same loop and hides the real fault, which on
    Windows is nearly always that the DLLs are present but unreachable.
    """
    installed = _enable_bundled_cuda() or [
        str(p) for p in (Path(sys.prefix) / "Lib/site-packages/nvidia").glob("*/bin")
    ]
    if installed:
        return (
            "The CUDA 12 runtime wheels are installed but could not be loaded. This is "
            "usually a version mismatch with the graphics driver, or a partial "
            "download — reinstall with: pip install --force-reinstall "
            "nvidia-cublas-cu12 nvidia-cudnn-cu12"
        )
    return (
        "For GPU transcription install the CUDA 12 runtime wheels: "
        "pip install nvidia-cublas-cu12 nvidia-cudnn-cu12"
    )


def _pick_device() -> tuple[str, str]:
    """Choose CPU or CUDA, without trusting device presence alone."""
    if _cuda_blocked:
        return "cpu", "int8"
    try:
        _add_cuda_dll_paths()
        import ctranslate2

        if ctranslate2.get_cuda_device_count() > 0:
            return "cuda", "float16"
    except Exception:
        pass
    return "cpu", "int8"


def _add_cuda_dll_paths() -> None:
    """Make the pip-installed CUDA wheels loadable on Windows.

    `nvidia-cublas-cu12` and `nvidia-cudnn-cu12` drop their DLLs under
    site-packages/nvidia/*/bin, which is not on the DLL search path. Without this,
    the libraries are installed and still cannot be found.
    """
    import os
    import sys

    if sys.platform != "win32" or not hasattr(os, "add_dll_directory"):
        return
    try:
        import nvidia
    except ImportError:
        return

    from pathlib import Path

    for package in Path(next(iter(nvidia.__path__))).iterdir():
        binary_dir = package / "bin"
        if binary_dir.is_dir():
            with contextlib.suppress(OSError):
                os.add_dll_directory(str(binary_dir))


def _short(exc: Exception) -> str:
    text = str(exc).strip().splitlines()
    return text[0][:160] if text else exc.__class__.__name__


async def transcribe(
    audio: bytes,
    *,
    engine: str = "faster_whisper",
    model: str | None = None,
    device: str = "auto",
    language: str | None = None,
) -> Transcript:
    """`audio` is a WAV byte string, 16 kHz mono."""
    spec = STT_ENGINES.get(engine)
    if spec is None:
        raise STTUnavailable(f"unknown speech-to-text engine '{engine}'")
    model = model or spec.default_model

    if engine == "faster_whisper":
        # Fetch the weights *before* starting the clock. A model not yet on disk is a
        # several-hundred-megabyte download, and counting that against the inference
        # timeout produces a "did not respond within 300s" failure on first use — which
        # is indistinguishable from the transcription hanging, the bug this timeout was
        # added to catch in the first place.
        await asyncio.to_thread(_load_faster_whisper, model, device)

    try:
        return await asyncio.wait_for(
            _dispatch(audio, spec, engine, model, device, language),
            timeout=TRANSCRIBE_TIMEOUT,
        )
    except TimeoutError:
        raise STTUnavailable(
            f"{spec.name} did not respond within {TRANSCRIBE_TIMEOUT:.0f}s. "
            f"If this is a large local model, try a smaller one in Settings -> Voice."
        ) from None


async def _dispatch(
    audio: bytes,
    spec: STTEngine,
    engine: str,
    model: str,
    device: str,
    language: str | None,
) -> Transcript:
    if engine == "faster_whisper":
        return await _transcribe_local(audio, model, device, language)
    if engine == "whisper_cpp":
        return await _transcribe_openai_shape(
            audio, spec, model, "http://127.0.0.1:8081/inference", key=None
        )

    key = get_secret(spec.secret_id or engine)
    if not key:
        raise STTUnavailable(
            f"{spec.name} needs an API key — connect it in Settings -> Voice"
        )
    if engine == "groq":
        return await _transcribe_openai_shape(
            audio, spec, model, "https://api.groq.com/openai/v1/audio/transcriptions", key
        )
    if engine == "openai":
        return await _transcribe_openai_shape(
            audio, spec, model, "https://api.openai.com/v1/audio/transcriptions", key
        )
    if engine == "deepgram":
        return await _transcribe_deepgram(audio, spec, model, key, language)
    if engine == "elevenlabs":
        return await _transcribe_elevenlabs(audio, spec, model, key)

    raise STTUnavailable(f"engine '{engine}' has no implementation")


async def _transcribe_local(
    audio: bytes, model: str, device: str, language: str | None
) -> Transcript:
    global _whisper_model, _whisper_key, _cuda_blocked

    import io
    import time

    def _run(chosen: str) -> Transcript:
        started = time.perf_counter()
        whisper = _load_faster_whisper(model, chosen)
        segments, info = whisper.transcribe(
            io.BytesIO(audio),
            language=language,
            beam_size=5,
            vad_filter=True,  # drops silence; large accuracy win on push-to-talk clips
            vad_parameters={"min_silence_duration_ms": 300},
            # Commands are short, so there is little context to disambiguate from.
            # Priming with the vocabulary that actually gets spoken at Helios turns
            # "play the fourth one" back into itself instead of "the fourth winner's on".
            initial_prompt=COMMAND_VOCABULARY,
            # A two-second clip that decodes to nothing useful should come back empty
            # rather than as a confident hallucination of whatever the prompt suggested.
            condition_on_previous_text=False,
            no_speech_threshold=0.6,
        )
        # Draining here, inside the worker thread, is deliberate: the generator is lazy,
        # so this is where the real work — and any backend failure — actually happens.
        text = "".join(s.text for s in segments).strip()
        return Transcript(
            text=text,
            engine="faster_whisper",
            model=model,
            duration=time.perf_counter() - started,
            language=getattr(info, "language", None),
        )

    try:
        return await asyncio.to_thread(_run, device)
    except STTUnavailable:
        raise
    except Exception as exc:
        if _cuda_blocked or (_whisper_key and _whisper_key[1] != "cuda"):
            raise STTUnavailable(f"transcription failed: {_short(exc)}") from exc

        # A GPU failure mid-inference leaves the CUDA context unusable, so the cached
        # model has to go with it — reusing it is what turns one error into every
        # later request hanging.
        log.warning("GPU transcription failed (%s) — retrying on CPU", _short(exc))
        _cuda_blocked = True
        _whisper_model = None
        _whisper_key = None
        try:
            return await asyncio.to_thread(_run, "cpu")
        except Exception as cpu_exc:
            raise STTUnavailable(
                f"transcription failed on CPU as well: {_short(cpu_exc)}"
            ) from cpu_exc


async def _transcribe_openai_shape(
    audio: bytes, spec: STTEngine, model: str, url: str, key: str | None
) -> Transcript:
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    files = {"file": ("audio.wav", audio, "audio/wav")}
    data = {"model": model, "response_format": "json"}
    async with httpx.AsyncClient(timeout=httpx.Timeout(90.0)) as client:
        resp = await client.post(url, headers=headers, files=files, data=data)
        if resp.status_code >= 400:
            raise STTUnavailable(f"{spec.name}: HTTP {resp.status_code} {resp.text[:200]}")
        body = resp.json()
    return Transcript(text=(body.get("text") or "").strip(), engine=spec.id, model=model)


async def _transcribe_deepgram(
    audio: bytes, spec: STTEngine, model: str, key: str, language: str | None
) -> Transcript:
    params = {"model": model, "smart_format": "true"}
    if language:
        params["language"] = language
    async with httpx.AsyncClient(timeout=httpx.Timeout(90.0)) as client:
        resp = await client.post(
            "https://api.deepgram.com/v1/listen",
            headers={"Authorization": f"Token {key}", "Content-Type": "audio/wav"},
            params=params,
            content=audio,
        )
        if resp.status_code >= 400:
            raise STTUnavailable(f"Deepgram: HTTP {resp.status_code} {resp.text[:200]}")
        body = resp.json()
    alt = body["results"]["channels"][0]["alternatives"][0]
    return Transcript(text=alt.get("transcript", "").strip(), engine=spec.id, model=model)


async def _transcribe_elevenlabs(
    audio: bytes, spec: STTEngine, model: str, key: str
) -> Transcript:
    async with httpx.AsyncClient(timeout=httpx.Timeout(90.0)) as client:
        resp = await client.post(
            "https://api.elevenlabs.io/v1/speech-to-text",
            headers={"xi-api-key": key},
            files={"file": ("audio.wav", audio, "audio/wav")},
            data={"model_id": model},
        )
        if resp.status_code >= 400:
            raise STTUnavailable(f"ElevenLabs: HTTP {resp.status_code} {resp.text[:200]}")
        body = resp.json()
    return Transcript(text=(body.get("text") or "").strip(), engine=spec.id, model=model)


def active_device() -> str | None:
    """Which device the local model actually ended up on, once one is loaded."""
    if _whisper_key is None:
        return "cpu (GPU unavailable)" if _cuda_blocked else None
    return _whisper_key[1]


def available() -> dict[str, dict[str, Any]]:
    """What can actually run right now, and why not when it can't."""
    out: dict[str, dict[str, Any]] = {}
    for eid, spec in STT_ENGINES.items():
        if eid == "faster_whisper":
            try:
                import faster_whisper  # noqa: F401

                ready = True
                device = active_device()
                if _cuda_blocked:
                    # Say so plainly: the difference between GPU and CPU here is the
                    # difference between half a second and half a minute.
                    reason = "installed — running on CPU, GPU libraries missing"
                elif device:
                    reason = f"installed — running on {device}"
                else:
                    reason = "installed"
            except ImportError:
                ready, reason = False, "pip install helios-core[voice]"
        elif spec.tier == 0:
            # We cannot know a local server is up without probing it, and claiming
            # "ready" for something that may not be running is the kind of small lie
            # that costs the user a confusing failure later.
            ready, reason = False, "needs a whisper.cpp server on 127.0.0.1:8081"
        else:
            ready = bool(get_secret(spec.secret_id or eid))
            reason = "connected" if ready else "no API key"
        out[eid] = {
            "id": eid,
            "name": spec.name,
            "tier": spec.tier,
            "models": list(spec.models),
            "defaultModel": spec.default_model,
            "note": spec.note,
            "ready": ready,
            "reason": reason,
        }
    return out
