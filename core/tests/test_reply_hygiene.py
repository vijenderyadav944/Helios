"""What reaches the user must be an answer, and only an answer.

Both failures here came out of one real conversation:

  * asked to play a song, Helios replied with the answer *and then* the vault excerpts,
    the step transcript, and four kilobytes of raw UI-element JSON — its own prompt,
    copied back out by a weak model;
  * two turns — "fortuner song" and "play the first song" — produced no reply at all,
    so the user could not tell whether it was thinking, broken, or ignoring them.
"""

from __future__ import annotations

import pytest

from helios.orchestrator import NOTHING_TO_SAY, _presentable


def test_an_answer_passes_through_untouched():
    reply = "I searched YouTube for Haryanvi songs and opened the results page."
    assert _presentable(reply) == reply


@pytest.mark.parametrize(
    "marker",
    [
        "Steps already carried out in this task",
        "Relevant memory (from the user's vault)",
        "Actions you have already carried out",
        "If the goal is now met, reply in plain text",
        "Current machine state (live, from the Health Agent)",
        "Folders on this machine",
        "Earlier in this session, most recent last",
    ],
)
def test_scaffolding_is_cut_off(marker):
    reply = f"Opened YouTube in Brave.\n\n{marker}:\n- some internal detail"

    out = _presentable(reply)

    assert out == "Opened YouTube in Brave."
    assert marker not in out


def test_the_raw_element_json_never_survives():
    """The exact shape seen: answer, then the transcript, then the element dump."""
    reply = (
        "I searched YouTube for 'Hariyanvi songs' in Brave.\n\n"
        "Steps already carried out in this task, with what they returned. Continue "
        'from here:\n- Read the on-screen elements\n  -> {"window": "YouTube - Brave", '
        '"count": 60, "elements": [{"name": "New Tab", "type": "ButtonControl"}]}'
    )

    out = _presentable(reply)

    assert out == "I searched YouTube for 'Hariyanvi songs' in Brave."
    assert "ButtonControl" not in out
    assert "elements" not in out


def test_a_reply_that_is_only_scaffolding_still_says_something():
    assert _presentable("Relevant memory (from the user's vault):\n- a note") == NOTHING_TO_SAY


@pytest.mark.parametrize("empty", ["", "   ", "\n\n", None])
def test_an_empty_reply_becomes_an_honest_sentence(empty):
    """Silence reads as a crash. Two real turns got nothing back at all."""
    out = _presentable(empty)

    assert out == NOTHING_TO_SAY
    assert out.strip()
