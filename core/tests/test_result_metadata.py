"""Facts pulled out of accessibility names, so results can be judged on evidence.

"it should analyse the views and all and also can understand from that which one is
the real video song". YouTube folds the view count, the age and the length into the
same accessibility string; splitting them into fields is what lets a model compare
candidates instead of guessing from the wording.
"""

from __future__ import annotations

import pytest

from helios.skills.screen import _annotate


@pytest.mark.parametrize(
    ("name", "views"),
    [
        ("Bairan - Banjaare, 6.6M views", 6_600_000),
        ("Some song 812K views", 812_000),
        ("Niche track 1,204 views", 1_204),
        ("Huge hit 1.2B views", 1_200_000_000),
        ("A single view 1 view", 1),
    ],
)
def test_view_counts_are_read_as_numbers(name, views):
    assert _annotate(name)["views"] == views


@pytest.mark.parametrize(
    ("name", "seconds"),
    [
        ("Bairan - Banjaare 4 minutes, 54 seconds", 294),
        ("Banjaare - Bairan (Lyrics) 2 minutes, 29 seconds", 149),
        ("Long mix 1 hours, 30 minutes, 0 seconds", 5400),
        ("Clip 3:45", 225),
        ("Epic 1:02:03", 3723),
    ],
)
def test_durations_are_read_as_seconds(name, seconds):
    assert _annotate(name)["seconds"] == seconds


def test_age_and_officialness_are_surfaced():
    facts = _annotate("Fortuner (Official Video) 1.2M views 3 months ago")

    assert facts["views"] == 1_200_000
    assert facts["age"] == "3 months ago"
    assert facts["looksOfficial"] is True


def test_a_plain_name_yields_nothing_rather_than_guesses():
    assert _annotate("Subscriptions") == {}
    assert _annotate("New Tab") == {}


def _row(name, y, x=400, **extra):
    return {"name": name, "type": "HyperlinkControl", "x": x, "y": y,
            "onScreen": True, **extra}


def test_a_loose_view_count_is_attached_to_its_video():
    """YouTube renders the count beside the title, not inside it.

    Left detached the model sees "272M views" floating free and cannot tell which of
    six results it belongs to — so comparing candidates on views is impossible.
    """
    from helios.skills.screen import _annotate, _attach_loose_facts

    elements = [
        _row("Bairan – Animated Love Story | Banjaare (Official Video)", 300),
        _row("272M views", 340, type="TextControl"),
        _row("5 months ago", 340, type="TextControl"),
        _row("Banjaare - Bairan (Lyrics)", 900),
        _row("31K views", 940, type="TextControl"),
    ]
    for element in elements:
        element.update(_annotate(element["name"]))
    _attach_loose_facts(elements)

    assert elements[0]["views"] == 272_000_000
    assert elements[0]["age"] == "5 months ago"
    assert elements[3]["views"] == 31_000, "the second video keeps its own count"


def test_a_statistic_does_not_land_on_a_nearby_label():
    """Observed live: "Live chat replay" acquired the video's 272M views.

    Proximity alone is not ownership — only something clickable can be a result.
    """
    from helios.skills.screen import _annotate, _attach_loose_facts

    elements = [
        _row("Bairan – Animated Love Story (Official Video)", 300),
        _row("Live chat replay", 380, type="ButtonControl"),
        _row("272M views", 400, type="TextControl"),
    ]
    for element in elements:
        element.update(_annotate(element["name"]))
    _attach_loose_facts(elements)

    assert "views" not in elements[1], "a button is not a search result"
    assert elements[0]["views"] == 272_000_000


def test_a_statistic_far_from_any_title_is_left_alone():
    from helios.skills.screen import _annotate, _attach_loose_facts

    elements = [_row("Some video", 300), _row("999K views", 1400, type="TextControl")]
    for element in elements:
        element.update(_annotate(element["name"]))
    _attach_loose_facts(elements)

    assert "views" not in elements[0], "a distant number belongs to a different result"


def test_the_real_song_is_distinguishable_from_the_lyrics_upload():
    """The judgement the user asked for, on the titles actually on their screen."""
    official = _annotate("Bairan - Banjaare (Official Video) 6.6M views 4 minutes, 54 seconds")
    lyrics = _annotate("Banjaare - Bairan (Lyrics) 31K views 2 minutes, 29 seconds")

    assert official["views"] > lyrics["views"]
    assert official.get("looksOfficial") and not lyrics.get("looksOfficial")
    assert 180 <= official["seconds"] <= 360, "a plausible song length"
