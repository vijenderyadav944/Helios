"""Whisper device selection must degrade, not die.

A machine with an NVIDIA GPU but no usable CUDA runtime reports a CUDA device and then
fails to load with a missing-DLL error (`cublas64_12.dll` is the usual one). CPU
transcription works fine there, so the only acceptable behaviour is to fall back.
"""

from __future__ import annotations

import sys
import types

import pytest

from helios.voice import stt


class _FakeWhisper:
    """Stands in for faster_whisper.WhisperModel, failing exactly like a missing DLL."""

    instantiated: list[tuple[str, str]] = []

    def __init__(self, model: str, device: str, compute_type: str) -> None:
        type(self).instantiated.append((device, compute_type))
        if device == "cuda":
            raise RuntimeError("Library cublas64_12.dll is not found or cannot be loaded")
        self.model = model
        self.device = device


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    """Isolate the module-level cache so tests do not leak into each other."""
    monkeypatch.setattr(stt, "_whisper_model", None, raising=False)
    monkeypatch.setattr(stt, "_whisper_key", None, raising=False)
    monkeypatch.setattr(stt, "_cuda_blocked", False, raising=False)
    _FakeWhisper.instantiated = []

    fake_module = types.ModuleType("faster_whisper")
    fake_module.WhisperModel = _FakeWhisper  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "faster_whisper", fake_module)
    yield


def test_cuda_failure_falls_back_to_cpu():
    model = stt._load_faster_whisper("tiny.en", "cuda")

    assert model.device == "cpu"
    assert _FakeWhisper.instantiated == [("cuda", "float16"), ("cpu", "int8")]


def test_cuda_failure_is_remembered():
    """One failed GPU load should stop us paying for the attempt on every utterance."""
    stt._load_faster_whisper("tiny.en", "cuda")

    assert stt._cuda_blocked is True
    assert stt._pick_device() == ("cpu", "int8")


def test_cpu_failure_surfaces_as_stt_unavailable():
    """A CPU failure has nowhere to fall back to, so it must be reported clearly."""

    class _AlwaysFails(_FakeWhisper):
        def __init__(self, model: str, device: str, compute_type: str) -> None:
            raise RuntimeError("model file is corrupt")

    sys.modules["faster_whisper"].WhisperModel = _AlwaysFails  # type: ignore[attr-defined]

    with pytest.raises(stt.STTUnavailable, match="could not load Whisper model"):
        stt._load_faster_whisper("tiny.en", "cpu")


def test_missing_dependency_names_the_fix():
    del sys.modules["faster_whisper"]

    import builtins

    real_import = builtins.__import__

    def _no_faster_whisper(name, *args, **kwargs):
        if name == "faster_whisper":
            raise ImportError("no module named faster_whisper")
        return real_import(name, *args, **kwargs)

    builtins.__import__ = _no_faster_whisper
    try:
        with pytest.raises(stt.STTUnavailable, match=r"pip install helios-core\[voice\]"):
            stt._load_faster_whisper("tiny.en", "cpu")
    finally:
        builtins.__import__ = real_import
