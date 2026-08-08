""""Ready" must mean the wake word can actually fire.

The report: "the hey helios call does not wake up helios even when it is set to on."
Three things were true at once on that machine — the models were not downloaded, so
`Model(...)` raised NO_SUCHFILE and the listener died silently; `available()` returned
`{"ready": True, "reason": "installed"}` because the *packages* imported; and the
status reported the wake word as "hey_helios" when openWakeWord ships no such model and
the listener was matching "Hey Jarvis". The user was saying the wrong words at a
listener that was not running, and every surface told them it was fine.
"""

from __future__ import annotations

import pytest

from helios.voice import wake


def test_no_models_on_disk_is_not_ready(monkeypatch):
    monkeypatch.setattr(wake, "_check_dependencies", lambda: None)
    monkeypatch.setattr(wake, "_models_present", lambda: False)
    monkeypatch.setattr(wake, "ensure_models", lambda **_: False)

    state = wake.available("hey_helios")

    assert state["ready"] is False
    assert "not downloaded" in state["reason"]


def test_readiness_names_the_phrase_that_actually_works(monkeypatch, tmp_path):
    """The single most useful thing this can say, given the complaint."""
    monkeypatch.setattr(wake, "_check_dependencies", lambda: None)
    monkeypatch.setattr(wake, "_models_present", lambda: True)
    monkeypatch.setattr(wake, "custom_model_path", lambda _: tmp_path / "absent.onnx")

    state = wake.available("hey_helios")

    assert state["ready"] is True
    assert state["phrase"] == wake.FALLBACK_PHRASE == "Hey Jarvis"
    assert state["custom"] is False
    assert "no 'Hey Helios' model" in state["reason"]


def test_a_trained_model_takes_over_the_phrase(monkeypatch, tmp_path):
    custom = tmp_path / "hey_helios.onnx"
    custom.write_bytes(b"pretend model")
    monkeypatch.setattr(wake, "_check_dependencies", lambda: None)
    monkeypatch.setattr(wake, "_models_present", lambda: True)
    monkeypatch.setattr(wake, "custom_model_path", lambda _: custom)

    state = wake.available("hey_helios")

    assert state["phrase"] == "Hey Helios"
    assert "custom" not in state


def test_missing_packages_still_report_that_first(monkeypatch):
    def boom() -> None:
        raise wake.WakeWordUnavailable("openwakeword is not installed")

    monkeypatch.setattr(wake, "_check_dependencies", boom)

    state = wake.available("hey_helios")

    assert state["ready"] is False
    assert "openwakeword" in state["reason"]


def test_a_silent_microphone_is_reported_as_not_ok(monkeypatch):
    """The actual cause of "hey jarvis and helios both are not working".

    Every input on the machine measured RMS ~11 out of 32767 — muted. openWakeWord ran
    happily on that silence, scored nothing, and the status went on saying "listening".
    """
    monkeypatch.setattr(wake, "microphone_signal", lambda **_: 11.0)

    state = wake.microphone_state()

    assert state["ok"] is False
    assert state["level"] == 11.0
    assert "muted" in state["reason"]


def test_a_live_microphone_is_reported_as_ok(monkeypatch):
    monkeypatch.setattr(wake, "microphone_signal", lambda **_: 850.0)

    assert wake.microphone_state()["ok"] is True


def test_no_input_device_is_distinguished_from_a_muted_one(monkeypatch):
    monkeypatch.setattr(wake, "microphone_signal", lambda **_: None)

    state = wake.microphone_state()

    assert state["ok"] is False
    assert "no usable input device" in state["reason"]


def test_the_models_really_are_on_this_machine_now():
    """Guards the download performed while fixing this — a real file, not a mock."""
    assert wake._models_present(), "run openwakeword.utils.download_models()"
