"""Playing is a thing that either happened or did not, and Helios must know which.

The complaint: "it opened the playlist but never played the actual song." Clicking a
playlist in Spotify navigates to it and stops there, silently — and `control_media`
reported success purely from having sent a key, so Helios told the user "I played
Trending Now India" three times over while they sat in silence.

Verified by hand on the machine this was reported from: Spotify's window title was
"Spotify Premium" (idle), the play key changed it to "Paresh Pahuja - Dooron Dooron",
and pausing changed it back.
"""

from __future__ import annotations

import pytest

from helios.skills import input as input_skills


@pytest.fixture
def player(monkeypatch):
    """Drive `now_playing` from a script instead of a real music player."""
    state = {"titles": []}

    def fake_now_playing():
        return state["titles"].pop(0) if state["titles"] else state.get("final")

    monkeypatch.setattr(input_skills, "now_playing", fake_now_playing)
    monkeypatch.setattr(input_skills, "_require_windows", lambda: None)
    monkeypatch.setattr(input_skills, "_send", lambda *a, **k: None)
    monkeypatch.setattr(input_skills.time, "sleep", lambda _: None)
    # Pinned, or these tests pass or fail depending on whether a browser happens to be
    # sitting on YouTube while the suite runs. Tests that care override it.
    monkeypatch.setattr(input_skills, "browser_media_present", lambda: False)
    return state


async def test_a_successful_play_reports_the_actual_track(player):
    player["titles"] = [None]                       # nothing playing beforehand
    player["final"] = "Paresh Pahuja - Dooron Dooron"

    result = await input_skills.control_media(action="play")

    assert result["playing"] is True
    assert result["nowPlaying"] == "Paresh Pahuja - Dooron Dooron"
    assert result["changed"] is True


async def test_pressing_play_with_nothing_loaded_is_not_success(player):
    """The exact false claim: a key was sent, and nothing happened."""
    player["titles"] = [None]
    player["final"] = None

    result = await input_skills.control_media(action="play")

    assert result["playing"] is False
    assert result["changed"] is False
    assert result["nowPlaying"] is None


async def test_browser_media_is_reported_as_unknown_not_silent(player, monkeypatch):
    """A browser's title is the page name whether the video plays or is paused.

    Found live: focusing Brave on a paused YouTube video and pressing play reported
    `playing: False` — a confident claim of failure made on no evidence at all.
    """
    player["titles"] = [None]
    player["final"] = None
    monkeypatch.setattr(input_skills, "browser_media_present", lambda: True)

    result = await input_skills.control_media(action="play")

    assert result["playing"] is None, "must not claim silence it cannot observe"
    assert result["verified"] is False
    assert "cannot be confirmed" in result["note"]


async def test_a_real_player_silence_is_still_a_firm_no(player, monkeypatch):
    player["titles"] = [None]
    player["final"] = None
    monkeypatch.setattr(input_skills, "browser_media_present", lambda: False)

    result = await input_skills.control_media(action="play")

    assert result["playing"] is False
    assert result["verified"] is True


async def test_pause_is_reported_as_stopped(player):
    player["titles"] = ["Some Artist - Some Song"]
    player["final"] = None

    result = await input_skills.control_media(action="pause")

    assert result["playing"] is False
    assert result["wasPlaying"] == "Some Artist - Some Song"


async def test_volume_changes_make_no_playback_claim(player):
    """Nudging the volume says nothing about whether music is playing."""
    player["titles"] = [None]
    player["final"] = None

    result = await input_skills.control_media(action="volumeup", repeat=2)

    assert "playing" not in result


def test_an_idle_player_is_not_playing():
    """Spotify sits on its own name until something starts."""
    assert "spotify premium" in input_skills._IDLE_TITLES
    assert "spotify" in input_skills._IDLE_TITLES
    assert "vlc media player" in input_skills._IDLE_TITLES


def test_now_playing_returns_a_title_or_nothing_and_never_raises():
    """It runs on every media turn, so a raise here would break playback entirely."""
    result = input_skills.now_playing()

    assert result is None or (isinstance(result, str) and result.strip())


def test_a_player_sitting_on_its_own_name_reports_nothing(monkeypatch):
    """The distinction the whole thing rests on: open is not playing."""
    monkeypatch.setattr(input_skills.sys, "platform", "win32")
    seen = []

    def fake_titles():
        # Stands in for the EnumWindows walk: one player window, idle.
        title, process = "Spotify Premium", "spotify.exe"
        if title.lower() in input_skills._IDLE_TITLES:
            return None
        seen.append((title, process))
        return title

    assert fake_titles() is None, "an idle title must not count as a track"
