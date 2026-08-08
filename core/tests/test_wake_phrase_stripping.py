"""The wake word must not become the command.

Reported: "after 10 attempts it shows processing logo and search the Jarvis in Spotify
without me saying any thing of that". The capture deliberately starts just *before* the
trigger so "Hey Jarvis, play something" arrives as one sentence — but that puts the
wake word inside the transcript, and saying only the wake word leaves nothing else. So
"hey jarvis" was dispatched as an instruction, and Helios dutifully searched Spotify
for Jarvis.
"""

from __future__ import annotations

import pytest

from helios.voice.pipeline import strip_wake_phrase


@pytest.mark.parametrize(
    "heard",
    ["hey jarvis", "Hey Jarvis.", "jarvis", "Jarvis!", "hey, jarvis", "Hey Jarvis!!",
     "  hey jarvis  ", "hello jarvis", "ok jarvis", "hey helios", "Helios."],
)
def test_the_wake_word_alone_is_not_a_command(heard):
    assert strip_wake_phrase(heard) is None


@pytest.mark.parametrize(
    ("heard", "command"),
    [
        ("hey jarvis play some music", "play some music"),
        ("Hey Jarvis, what time is it?", "what time is it?"),
        ("jarvis open spotify", "open spotify"),
        ("Hey Helios - pause the song", "pause the song"),
        ("hey jarvis. play bairan", "play bairan"),
    ],
)
def test_the_instruction_after_it_survives(heard, command):
    assert strip_wake_phrase(heard) == command


@pytest.mark.parametrize(
    "heard",
    [
        "play the Jarvis soundtrack",
        "search for jarvis on youtube",
        "who is Jarvis in Iron Man",
        "open spotify and play something",
    ],
)
def test_a_real_request_mentioning_the_word_is_untouched(heard):
    """Only a *leading* wake word is stripped — this is the risk of the whole idea."""
    assert strip_wake_phrase(heard) == heard


def test_an_empty_transcript_is_not_a_command():
    assert strip_wake_phrase("") is None
    assert strip_wake_phrase("   ") is None
    assert strip_wake_phrase(None) is None


def test_push_to_talk_text_passes_straight_through():
    """No wake word present at all: the whole utterance is the command."""
    assert strip_wake_phrase("play some music") == "play some music"
