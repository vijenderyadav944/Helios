"""Global hotkey parsing.

A malformed combination has to be rejected before registration, because
`RegisterHotKey` claims the key at the OS level — getting it wrong takes a key away
from every other application on the machine.
"""

from __future__ import annotations

import pytest

from helios.hotkey import MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN, HotkeyError, parse


@pytest.mark.parametrize(
    ("combination", "mods", "key"),
    [
        ("ctrl+shift+space", MOD_CONTROL | MOD_SHIFT, 0x20),
        ("alt+h", MOD_ALT, ord("H")),
        ("win+shift+a", MOD_WIN | MOD_SHIFT, ord("A")),
        ("ctrl+alt+f2", MOD_CONTROL | MOD_ALT, 0x71),
        ("CTRL+SHIFT+Space", MOD_CONTROL | MOD_SHIFT, 0x20),  # case-insensitive
        ("  ctrl + shift + space  ", MOD_CONTROL | MOD_SHIFT, 0x20),  # tolerant of spaces
    ],
)
def test_valid_combinations(combination, mods, key):
    assert parse(combination) == (mods, key)


def test_a_bare_key_is_refused():
    """Claiming an unmodified key globally would break typing everywhere."""
    with pytest.raises(HotkeyError, match="needs a modifier"):
        parse("space")


def test_modifiers_alone_are_refused():
    with pytest.raises(HotkeyError, match="needs a key too"):
        parse("ctrl+shift")


def test_unknown_keys_are_named_in_the_error():
    with pytest.raises(HotkeyError, match="flurb"):
        parse("ctrl+shift+flurb")


def test_two_keys_are_refused():
    with pytest.raises(HotkeyError, match="more than one key"):
        parse("ctrl+a+b")


@pytest.mark.parametrize("empty", ["", "   ", "+", "  +  "])
def test_empty_is_refused(empty):
    with pytest.raises(HotkeyError):
        parse(empty)


def test_control_and_ctrl_are_the_same_thing():
    assert parse("control+space") == parse("ctrl+space")
    assert parse("super+space") == parse("win+space")


def test_overlay_maps_events_to_states():
    from helios.overlay import _state_for

    assert _state_for({"topic": "voice.capture.started"}) == "listening"
    assert _state_for({"topic": "model.routed"}) == "thinking"
    assert _state_for({"topic": "voice.speaking"}) == "speaking"
    assert _state_for({"topic": "agent.health.reading"}) is None

    # A user turn is the echo of what was heard and must not clear the indicator;
    # the assistant's turn is what ends the exchange.
    assert _state_for({"topic": "conversation.turn", "payload": {"role": "user"}}) is None
    assert _state_for({"topic": "conversation.turn", "payload": {"role": "assistant"}}) == "idle"
