"""Element ranking: page content before window furniture, in reading order.

The failure: on a YouTube results page, `find_elements` returned sixty entries that
were entirely browser chrome — tab strip, Close buttons, "New Tab", "Tab search" — and
not one video title. Chrome sits near the root of the UIA tree and is always on screen,
so it both filled the traversal budget and won the only sort key there was. Helios then
told the user it could not find the song, while looking straight at it.

Reading order matters just as much: "play the first song" is a position, and positions
only mean something if the list comes back top to bottom.
"""

from __future__ import annotations

from helios.skills.screen import _is_chrome, _rank


def _el(name, kind="TextControl", x=0, y=0, on=True):
    return ({"name": name, "type": kind, "x": x, "y": y, "onScreen": on}, object())


CHROME = [
    _el("New Tab", "ButtonControl", 1639, 25),
    _el("Close", "ButtonControl", 1592, 26),
    _el("Tab search", "ButtonControl", 1732, 26),
    _el("(9) Hariyanvi songs - YouTube", "TabItemControl", 1543, 25),
    _el("Open Gemini in Brave", "ButtonControl", 1660, 25),
]
VIDEOS = [
    _el("Fortuner (Official Video)", "HyperlinkControl", 400, 700),
    _el("Mithi Bole Bangro", "HyperlinkControl", 400, 300),
    _el("Kya Smile Hai Pranjal Dahiya", "HyperlinkControl", 400, 500),
]


def test_window_furniture_is_recognised():
    assert all(_is_chrome(d) for d, _ in CHROME)
    assert not any(_is_chrome(d) for d, _ in VIDEOS)


def test_content_outranks_chrome_when_the_limit_bites():
    """The real case: far more chrome than slots, and it used to win every one."""
    kept = _rank(CHROME * 12 + VIDEOS, needle="", limit=3)
    names = [d["name"] for d, _ in kept]

    assert names == [
        "Mithi Bole Bangro",
        "Kya Smile Hai Pranjal Dahiya",
        "Fortuner (Official Video)",
    ], names


def test_results_come_back_in_reading_order():
    """Top to bottom, so "the first song" and "the third one" mean what they say."""
    kept = _rank(VIDEOS, needle="", limit=10)

    assert [d["y"] for d, _ in kept] == [300, 500, 700]


def test_chrome_is_still_available_after_the_content():
    """Deprioritised, not discarded — sometimes the tab strip is the point."""
    kept = _rank(CHROME + VIDEOS, needle="", limit=20)
    names = [d["name"] for d, _ in kept]

    assert "New Tab" in names
    assert names.index("Fortuner (Official Video)") < names.index("New Tab")


def test_a_named_search_puts_the_best_match_first():
    kept = _rank(CHROME + VIDEOS, needle="fortuner", limit=5)

    assert kept[0][0]["name"] == "Fortuner (Official Video)"


def test_an_exact_name_beats_a_longer_partial_match():
    items = [
        _el("Fortuner (Official Video) - remix reaction", "HyperlinkControl", 0, 100),
        _el("fortuner", "HyperlinkControl", 0, 400),
    ]
    kept = _rank(items, needle="fortuner", limit=5)

    assert kept[0][0]["name"] == "fortuner"


def test_offscreen_results_rank_below_visible_ones():
    below = _el("Some song below the fold", "HyperlinkControl", 400, 8200, on=False)
    kept = _rank([below] + VIDEOS, needle="", limit=10)

    assert kept[-1][0]["name"] == "Some song below the fold"


def test_duplicates_at_the_same_spot_are_collapsed():
    """A link and its text node are one thing to a person, and one slot in the limit."""
    duped = [
        _el("Fortuner (Official Video)", "HyperlinkControl", 400, 700),
        _el("Fortuner (Official Video)", "TextControl", 402, 701),
    ]
    assert len(_rank(duped, needle="", limit=10)) == 1
