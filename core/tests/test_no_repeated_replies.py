"""Never give the same answer twice in a row.

From a real session, verbatim. The user asked for the `f` key; Helios heard `f11`:

    You    : But it didn't go full screen, it is the F button.
    Helios : I already pressed `f11` to toggle full screen mode in the Brave browser.
    You    : Note the F11 only F keyboard.
    Helios : I already pressed `f11` to toggle full screen mode in the Brave browser.
    You    : Idiot the simple F key, F key.
    Helios : I already pressed `f11` to toggle full screen mode in the Brave browser.

Five times. A repeat is not a harmless duplicate — the user is asking again *because*
the previous answer failed, so repeating it is proof of not listening.
"""

from __future__ import annotations

import pytest

from helios.orchestrator import _same_answer
from helios.providers import Message


class _Turns:
    """Just enough orchestrator to exercise the guard."""

    def __init__(self, history):
        self.history = history

    _not_again = None  # bound below


@pytest.fixture
def guard():
    from helios.orchestrator import Orchestrator

    def run(reply: str, history: list[Message]) -> str:
        stub = _Turns(history)
        return Orchestrator._not_again(stub, reply)

    return run


F11 = "I already pressed `f11` to toggle full screen mode in the Brave browser."


# ---- the guard -------------------------------------------------------------


def test_the_same_answer_twice_is_replaced(guard):
    out = guard(F11, [Message("user", "the F key"), Message("assistant", F11)])

    assert out != F11
    assert "did not work" in out
    assert "something different" in out


def test_a_reworded_repeat_is_still_a_repeat(guard):
    """A model regenerating the same thought rarely produces identical bytes."""
    reworded = "I pressed f11 to toggle the full screen mode in Brave browser already."

    out = guard(reworded, [Message("assistant", F11)])

    assert out != reworded


def test_a_genuinely_different_answer_passes_through(guard):
    fresh = "I pressed the f key in Brave. The video is now full screen."

    assert guard(fresh, [Message("assistant", F11)]) == fresh


def test_the_first_answer_is_never_suppressed(guard):
    assert guard(F11, []) == F11
    assert guard(F11, [Message("user", "make it full screen")]) == F11


def test_short_confirmations_may_legitimately_repeat(guard):
    """"Done." twice is fine; it is long non-answers that signal a loop."""
    assert guard("Done.", [Message("assistant", "Opened it.")]) == "Done."


def test_an_empty_reply_is_left_to_the_other_guard(guard):
    assert guard("", [Message("assistant", F11)]) == ""


# ---- the comparison --------------------------------------------------------


def test_identical_text_is_the_same_answer():
    assert _same_answer(F11, F11)


def test_near_identical_text_is_the_same_answer():
    assert _same_answer(
        "I already pressed f11 to toggle full screen mode in the Brave browser",
        "I pressed `f11` to toggle full screen mode in Brave browser already",
    )


def test_different_actions_are_not_the_same_answer():
    assert not _same_answer(
        "I pressed f11 to toggle full screen in Brave",
        "I duplicated the tab by opening the same URL in a new one",
    )


def test_same_topic_different_outcome_is_not_a_repeat():
    """Reporting a failure after reporting a success is new information."""
    assert not _same_answer(
        "I pressed the f key and the video went full screen",
        "I pressed the f key but nothing happened, the page may not be focused",
    )
