"""A page mid-render must not be reported as an empty page.

The failure: "search bairan on YouTube and play the first video" came back as "the
results page didn't load any video thumbnails or titles — only browser UI elements were
detected". The elements were real and correct a minute later. UI Automation exposes a
Chromium window's tab strip long before its document, so reading the screen the instant
a search is submitted truthfully returns furniture and nothing else — and Helios
reported that as fact rather than as "not yet".

The same shape appears in the earlier transcript, where the first read returned
`{"count": 0, "elements": []}` and the very next one returned sixty.
"""

from __future__ import annotations

import pytest

from helios.skills import screen


@pytest.fixture(autouse=True)
def instant(monkeypatch):
    """No real waiting — the pause is what is under test, not how long it takes."""
    monkeypatch.setattr(screen.time, "sleep", lambda _: None)


def _el(name, kind="HyperlinkControl", y=300):
    return ({"name": name, "type": kind, "x": 400, "y": y, "onScreen": True}, object())


CHROME_ONLY = [_el("New Tab", "ButtonControl", 25), _el("Close", "ButtonControl", 26)]
LOADED = [_el("Bairan - Banjaare"), _el("Banjaare - Bairan (Lyrics)", y=600)]


def _scripted(monkeypatch, readings):
    """_search returns each reading in turn, then repeats the last."""
    calls = {"n": 0}

    def fake_search(auto, window, needle, control_type, limit):
        index = min(calls["n"], len(readings) - 1)
        calls["n"] += 1
        return object(), "bairan - YouTube - Brave", readings[index]

    monkeypatch.setattr(screen, "_search", fake_search)
    return calls


def test_it_waits_for_content_to_appear(monkeypatch):
    calls = _scripted(monkeypatch, [[], CHROME_ONLY, CHROME_ONLY, LOADED])

    title, pairs = screen._settled(object(), None, "", None)

    assert [d["name"] for d, _ in pairs] == ["Bairan - Banjaare", "Banjaare - Bairan (Lyrics)"]
    assert calls["n"] == 4, "should have retried until content showed up"
    assert "bairan" in title


def test_a_settled_page_costs_nothing(monkeypatch):
    """The common case must not pay for the rare one."""
    calls = _scripted(monkeypatch, [LOADED])

    screen._settled(object(), None, "", None)

    assert calls["n"] == 1, "no retry when content is already there"


def test_it_gives_up_rather_than_waiting_forever(monkeypatch):
    calls = _scripted(monkeypatch, [CHROME_ONLY])

    title, pairs = screen._settled(object(), None, "", None)

    assert calls["n"] == screen.SETTLE_ATTEMPTS
    assert pairs == CHROME_ONLY, "returns what it has rather than raising"


def test_a_genuinely_empty_window_still_returns(monkeypatch):
    _scripted(monkeypatch, [[]])

    title, pairs = screen._settled(object(), None, "", None)

    assert pairs == []


def test_chrome_alone_is_not_content(monkeypatch):
    """The whole judgement rests on this: furniture must not count as a loaded page."""
    assert all(screen._is_chrome(d) for d, _ in CHROME_ONLY)
    assert not any(screen._is_chrome(d) for d, _ in LOADED)
