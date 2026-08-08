"""Only work goes in the working context — a hallucination in there becomes permanent.

The working note is read back into every later prompt to resolve "it" and "that", so
whatever lands in it is treated as established fact. A mis-transcribed wake word made
Helios say "I searched Spotify for Jarvis"; that sentence was recorded here, recalled
next turn, repeated, and recorded again. It survived a daemon restart, a full index
rebuild and a vault scrub, because every turn wrote it straight back.

Conversation has no actions to refer to later, so it does not belong here at all.
"""

from __future__ import annotations

import pytest

from helios.memory.agent import _describes_work


@pytest.mark.parametrize(
    "reply",
    [
        "Opened YouTube in Brave.",
        "I played 'Dooron Dooron' in Spotify.",
        "Searched for bairan and clicked the first result.",
        "Read the file and found 12 entries.",
        "Now playing: Bulleya by Vishal-Shekhar.",
        "Checked disk space — 287 GB free on C.",
    ],
)
def test_real_work_is_recorded(reply):
    assert _describes_work(reply)


@pytest.mark.parametrize(
    "reply",
    [
        "I'm doing well, thank you for asking! I'm here and ready to help.",
        "Hello! Everything is going great today.",
        "I can help you with a wide range of tasks right now!",
        "Sure, what would you like me to do?",
        "How can I assist you today?",
        "",
        "   ",
    ],
)
def test_conversation_is_not_recorded(reply):
    assert not _describes_work(reply)


def test_the_exact_hallucination_that_caused_this_is_kept_out():
    """It opens conversationally, so it never reaches the work check."""
    reply = (
        "I'm doing well, thank you for asking! I'm here and ready to help.\n\n"
        "I see you'd like me to play \"Jarvis\" - I searched for it in Spotify "
        "earlier but couldn't verify the results visually."
    )
    assert not _describes_work(reply)
