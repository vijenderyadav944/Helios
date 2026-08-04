"""The pip-installed CUDA libraries have to be findable, not merely present.

`nvidia-cublas-cu12` and `nvidia-cudnn-cu12` put their DLLs in
`site-packages/nvidia/*/bin`, a directory on no search path at all. PyTorch registers
those itself; CTranslate2 — what faster-whisper runs on — does not. So installing the
wheels changed nothing: the loader went on reporting "cublas64_12.dll is not found" and
advising the user to install the very packages they had just installed.
"""

from __future__ import annotations

import os
import sys

import pytest

from helios.voice import stt


@pytest.fixture
def fake_wheels(tmp_path, monkeypatch):
    """A site-packages tree shaped like the real wheels leave it."""
    root = tmp_path / "Lib" / "site-packages" / "nvidia"
    for package, dll in (("cublas", "cublas64_12.dll"), ("cudnn", "cudnn64_9.dll")):
        directory = root / package / "bin"
        directory.mkdir(parents=True)
        (directory / dll).write_bytes(b"not really a dll")
    # An installed package that shipped no DLLs must not be registered. The name is
    # deliberately distinctive: pytest builds tmp_path from the test's own name, so a
    # generic marker like "empty" matches the enclosing path and the check passes for
    # the wrong reason.
    (root / "zz_no_dlls_here" / "bin").mkdir(parents=True)

    monkeypatch.setattr(sys, "prefix", str(tmp_path))
    monkeypatch.setattr(stt, "_cuda_dlls_added", False)
    monkeypatch.setattr(os, "name", "nt")

    registered: list[str] = []
    monkeypatch.setattr(os, "add_dll_directory", registered.append, raising=False)
    monkeypatch.setenv("PATH", "")
    return registered


def test_directories_holding_dlls_are_registered(fake_wheels):
    added = stt._enable_bundled_cuda()

    assert len(added) == 2, added
    assert any(a.endswith(os.path.join("cublas", "bin")) for a in added)
    assert any(a.endswith(os.path.join("cudnn", "bin")) for a in added)
    assert fake_wheels == added, "os.add_dll_directory must be called for each"


def test_directories_without_dlls_are_skipped(fake_wheels):
    assert not any("zz_no_dlls_here" in a for a in stt._enable_bundled_cuda())


def test_path_is_updated_too(fake_wheels):
    """CTranslate2 resolves some dependencies through PATH, not the directory table."""
    stt._enable_bundled_cuda()

    entries = os.environ["PATH"].split(os.pathsep)
    assert any("cublas" in e for e in entries)


def test_it_only_runs_once(fake_wheels):
    first = stt._enable_bundled_cuda()
    second = stt._enable_bundled_cuda()

    assert first and second == []
    assert len(fake_wheels) == 2, "directories must not be registered twice"


def test_the_hint_stops_recommending_what_is_installed(fake_wheels):
    """Being told to install a package you already have hides the real fault."""
    hint = stt.cuda_hint()

    assert "installed but could not be loaded" in hint
    assert "force-reinstall" in hint


def test_the_hint_still_helps_when_nothing_is_installed(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "prefix", str(tmp_path))
    monkeypatch.setattr(stt, "_cuda_dlls_added", False)

    hint = stt.cuda_hint()

    assert "pip install nvidia-cublas-cu12 nvidia-cudnn-cu12" in hint
    assert "could not be loaded" not in hint


def test_non_windows_is_left_alone(tmp_path, monkeypatch):
    """Linux resolves these through the loader's own paths; meddling would break it."""
    monkeypatch.setattr(os, "name", "posix")
    monkeypatch.setattr(stt, "_cuda_dlls_added", False)
    monkeypatch.setattr(sys, "prefix", str(tmp_path))

    assert stt._enable_bundled_cuda() == []
