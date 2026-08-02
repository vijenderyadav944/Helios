"""The lazy-CUDA-failure path.

The bug this covers: ctranslate2 initialises CUDA lazily, so constructing a model on a
machine without cuBLAS succeeds and only fails at the first matrix multiply — mid
transcription. After that the CUDA context is unusable and every later request hangs
rather than erroring. So the fallback has to trigger on *inference*, not construction,
and it has to drop the cached model when it does.
"""

from __future__ import annotations

import sys
import types

import pytest

from helios.voice import stt

CUBLAS_ERROR = "Library cublas64_12.dll is not found or cannot be loaded"


class _Whisper:
    """Fails exactly the way ctranslate2 does: at inference, not at construction."""

    fail_on_cuda_inference = True
    built: list[str] = []

    def __init__(self, model: str, device: str, compute_type: str) -> None:
        type(self).built.append(device)
        self.model = model
        self.device = device

    def transcribe(self, _audio, **_kwargs):
        if self.device == "cuda" and type(self).fail_on_cuda_inference:
            def _explode():
                raise RuntimeError(CUBLAS_ERROR)
                yield  # pragma: no cover

            return _explode(), types.SimpleNamespace(language="en")

        def _segments():
            yield types.SimpleNamespace(text="hello there")

        return _segments(), types.SimpleNamespace(language="en")


@pytest.fixture(autouse=True)
def fake_backend(monkeypatch):
    monkeypatch.setattr(stt, "_whisper_model", None, raising=False)
    monkeypatch.setattr(stt, "_whisper_key", None, raising=False)
    monkeypatch.setattr(stt, "_cuda_blocked", False, raising=False)
    # Mirror the real chooser, including its `_cuda_blocked` short-circuit — stubbing
    # that away would bypass the behaviour these tests exist to check.
    monkeypatch.setattr(
        stt,
        "_pick_device",
        lambda: ("cpu", "int8") if stt._cuda_blocked else ("cuda", "float16"),
    )
    _Whisper.built = []
    _Whisper.fail_on_cuda_inference = True

    module = types.ModuleType("faster_whisper")
    module.WhisperModel = _Whisper  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "faster_whisper", module)
    yield


async def test_lazy_cuda_failure_falls_back_and_still_transcribes():
    result = await stt.transcribe(b"", engine="faster_whisper", model="base.en")

    assert result.text == "hello there"
    # Built on CUDA, proved it, failed, then rebuilt on CPU.
    assert _Whisper.built == ["cuda", "cpu"]


async def test_failure_is_remembered_so_later_calls_skip_the_gpu():
    await stt.transcribe(b"", engine="faster_whisper", model="base.en")
    _Whisper.built = []

    await stt.transcribe(b"", engine="faster_whisper", model="base.en")

    # Second call reuses the cached CPU model; no CUDA attempt at all.
    assert "cuda" not in _Whisper.built
    assert stt._cuda_blocked is True
    assert stt.active_device() == "cpu"


async def test_working_gpu_is_used_and_not_downgraded():
    _Whisper.fail_on_cuda_inference = False

    result = await stt.transcribe(b"", engine="faster_whisper", model="base.en")

    assert result.text == "hello there"
    assert _Whisper.built == ["cuda"]
    assert stt._cuda_blocked is False


async def test_cpu_failure_surfaces_rather_than_hanging(monkeypatch):
    class _AlwaysFails(_Whisper):
        def transcribe(self, _audio, **_kwargs):
            def _explode():
                raise RuntimeError("model file is corrupt")
                yield  # pragma: no cover

            return _explode(), types.SimpleNamespace(language="en")

    sys.modules["faster_whisper"].WhisperModel = _AlwaysFails  # type: ignore[attr-defined]

    # It still degrades to CPU first; when that fails too the error is reported
    # rather than swallowed or retried forever.
    with pytest.raises(stt.STTUnavailable, match="model file is corrupt"):
        await stt.transcribe(b"", engine="faster_whisper", model="base.en")
    assert "cpu" in _Whisper.built


async def test_a_wedged_backend_times_out(monkeypatch):
    """A request that never returns is worse than one that fails."""
    import asyncio

    async def _never(*_args, **_kwargs):
        await asyncio.sleep(3600)

    monkeypatch.setattr(stt, "_dispatch", _never)
    monkeypatch.setattr(stt, "TRANSCRIBE_TIMEOUT", 0.05)

    with pytest.raises(stt.STTUnavailable, match="did not respond within"):
        await stt.transcribe(b"", engine="faster_whisper", model="base.en")


def test_availability_names_the_device_it_is_actually_on(monkeypatch):
    monkeypatch.setattr(stt, "_cuda_blocked", True, raising=False)
    info = stt.available()["faster_whisper"]

    assert info["ready"] is True
    assert "CPU" in info["reason"]
