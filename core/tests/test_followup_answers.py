"""A one-word answer has to carry the question it answers.

Verbatim from a real session, twice in a row:

    Helios : ...The first song appears to be "Bairan" by "Bairan".
             Would you like me to play this song?
    User   : Yes.
    Helios : I'm not sure which specific song you'd like me to play.
    User   : first one
    Helios : ...Would you like me to play this song?

The transcript was in the prompt the whole time. The model simply did not join the
answer to its own question, and no amount of instructing it to will guarantee that it
does. Restating the question inside the goal removes the need to join anything.
"""

from __future__ import annotations

import pytest

from helios.orchestrator import _resolve_followup
from helios.providers import Message


def _exchange(answer, question="The first song appears to be 'Bairan'. Shall I play it?"):
    return [Message("user", "play the first song"), Message("assistant", question),
            Message("user", answer)]


@pytest.mark.parametrize(
    "answer",
    ["Yes.", "yes", "yeah", "yep", "sure", "ok", "okay", "go ahead", "do it",
     "proceed", "confirm", "haan", "theek hai", "Go on."],
)
def test_agreement_carries_the_question(answer):
    out = _resolve_followup(answer, _exchange(answer))

    assert "Shall I play it?" in out
    assert "Do not ask the same question again" in out
    assert out.startswith(answer.strip())


@pytest.mark.parametrize(
    "answer",
    ["first one", "the first one", "second", "play the first song", "the top result",
     "3rd", "last one", "next one", "1"],
)
def test_a_choice_carries_the_question_too(answer):
    out = _resolve_followup(answer, _exchange(answer))

    assert "Shall I play it?" in out
    assert out.startswith(answer.strip())


def test_a_real_instruction_is_left_completely_alone():
    """Only answers get expanded — a fresh request must reach the planner verbatim."""
    text = "open Spotify and search for something else"
    assert _resolve_followup(text, _exchange(text)) == text


def test_nothing_is_attached_when_the_last_turn_was_not_a_question():
    history = [
        Message("assistant", "I have opened Spotify for you."),
        Message("user", "yes"),
    ]
    assert _resolve_followup("yes", history) == "yes"


def test_nothing_is_attached_at_the_start_of_a_conversation():
    assert _resolve_followup("yes", [Message("user", "yes")]) == "yes"


def test_only_the_question_itself_is_quoted():
    """Trailing chatter after the '?' is not part of what was asked."""
    question = "Would you like me to play this song? Let me know either way."
    out = _resolve_followup("yes", _exchange("yes", question))

    assert "Would you like me to play this song?" in out
    assert "Let me know either way" not in out


def test_a_very_long_question_is_trimmed():
    question = "x" * 900 + " Shall I go ahead?"
    out = _resolve_followup("yes", _exchange("yes", question))

    assert "Shall I go ahead?" in out
    assert len(out) < 900
