"""Clicking a video should not need permission; clicking "Delete account" should.

The complaint: "it asks for approvals even when it is not very important — clicking a
video, playing song, searching the web". Those were level 2 *and* flagged irreversible,
so they confirmed twice over. A prompt for every video is how people learn to approve
without reading, which is exactly what makes the level 3 and 4 prompts worth having.

The risk in a click was never the clicking — it is what is underneath. So the level
moved down and the judgement moved to the target's own label.
"""

from __future__ import annotations

import pytest

from helios.permissions.levels import CAPABILITIES, Level
from helios.skills.screen import _risky


def test_the_everyday_actions_are_allowed_outright():
    for capability in ("input.navigate", "browser.navigate", "screen.inspect"):
        assert CAPABILITIES[capability].level <= Level.SAFE, capability


def test_arbitrary_input_is_still_gated():
    """Typing and blind coordinate clicks keep their prompt — they are not navigation."""
    assert CAPABILITIES["input.control"].level >= Level.MEDIUM
    assert not CAPABILITIES["input.control"].reversible


@pytest.mark.parametrize(
    "name",
    [
        "Bairan - Banjaare 4 minutes, 54 seconds",
        "Jhol | Coke Studio Pakistan | Season 15",
        "Play (k)",
        "Next video",
        "Shreya Ghoshal X Hargun Kaur Mashup 2026",
        "Search",
        "Skip ad",
    ],
)
def test_ordinary_targets_go_through_without_asking(name):
    assert not _risky(name), f"{name!r} should not need a confirmation"


@pytest.mark.parametrize(
    "name",
    [
        "Delete account",
        "Remove from library",
        "Permanently delete",
        "Buy now",
        "Proceed to checkout",
        "Confirm payment",
        "Uninstall",
        "Send message",
        "Publish",
        "Sign out",
        "Allow access",
        "Block user",
    ],
)
def test_irreversible_targets_still_confirm(name):
    assert _risky(name), f"{name!r} should be confirmed before clicking"


def test_the_word_must_stand_alone():
    """Substring matching would catch "Undelete" and half of YouTube."""
    assert not _risky("Undeleted scenes documentary")
    assert not _risky("Confirmation bias explained")
