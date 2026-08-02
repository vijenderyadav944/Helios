"""Elements below the fold.

The bug: a long page reports results in document space, so a YouTube result comes back
at y=8281 on a 1080-pixel screen. `click` correctly refuses coordinates off the desktop,
so Helios found the video and then reported that it could not click anything — which is
what it told the user.
"""

from __future__ import annotations

import sys

import pytest

from helios.skills import screen as screen_skills

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows screen APIs")


@pytest.fixture(autouse=True)
def desktop(monkeypatch):
    monkeypatch.setattr(screen_skills, "_desktop", lambda: (0, 0, 1920, 1080))


def test_on_screen_bounds():
    assert screen_skills._on_screen(960, 540) is True
    assert screen_skills._on_screen(0, 0) is True
    assert screen_skills._on_screen(1919, 1079) is True

    # The real numbers from a YouTube results page.
    assert screen_skills._on_screen(696, 8196) is False
    assert screen_skills._on_screen(542, 8281) is False
    assert screen_skills._on_screen(1920, 540) is False
    assert screen_skills._on_screen(-5, 540) is False


class _Rect:
    def __init__(self, x, y, w=120, h=30):
        self._x, self._y, self._w, self._h = x, y, w, h

    def width(self):
        return self._w

    def height(self):
        return self._h

    def xcenter(self):
        return self._x

    def ycenter(self):
        return self._y


class _Element:
    def __init__(self, name, y, control="HyperlinkControl", x=696):
        self.Name = name
        self.ControlTypeName = control
        self.IsEnabled = True
        self.BoundingRectangle = _Rect(x, y)
        self._children: list[_Element] = []

    def GetChildren(self):
        return self._children


def test_describe_flags_off_screen_elements():
    visible = screen_skills._describe(_Element("Playing now", 540))
    below = screen_skills._describe(_Element("Result nine", 8196))

    assert visible is not None and visible["onScreen"] is True
    assert below is not None and below["onScreen"] is False
    # Off-screen elements are still reported — they can be scrolled to.
    assert below["y"] == 8196


def test_visible_elements_are_returned_first():
    """The limit must not be spent on things the caller cannot act on."""
    root = _Element("root", 0, control="PaneControl")
    root._children = [
        _Element("Way below the fold", 8196),
        _Element("Also below", 7955),
        _Element("On screen here", 540),
        _Element("Below again", 7100),
        _Element("On screen too", 620),
    ]

    found = screen_skills._walk(root, "", None, 10)
    names = [e["name"] for e in found]

    assert names[:2] == ["On screen here", "On screen too"], names
    assert all(not e["onScreen"] for e in found[2:])


def test_collect_keeps_the_element_alongside_its_description():
    """Scrolling into view is a call on the element, not something a coordinate can do."""
    root = _Element("root", 0, control="PaneControl")
    child = _Element("A result", 8196)
    root._children = [child]

    pairs = screen_skills._collect(root, "", None, 10)

    assert len(pairs) == 1
    described, element = pairs[0]
    assert described["name"] == "A result"
    assert element is child


def test_collapsed_elements_are_skipped():
    element = _Element("Zero size", 540)
    element.BoundingRectangle = _Rect(696, 540, w=0, h=0)
    assert screen_skills._describe(element) is None


def test_unnamed_elements_are_skipped():
    """An element with no name cannot be referred to, so it is not a usable target."""
    assert screen_skills._describe(_Element("", 540)) is None
    assert screen_skills._describe(_Element("   ", 540)) is None


class _Window(_Element):
    """A top-level window, so `_roots` has something to enumerate."""

    def __init__(self, title, children):
        super().__init__(title, 0, control="WindowControl")
        self._children = children


class _Auto:
    """Stands in for the uiautomation module."""

    def __init__(self, foreground, others):
        self._foreground = foreground
        self._root = _Window("desktop", [foreground, *others])

    def GetForegroundControl(self):
        return self._foreground

    def GetRootControl(self):
        return self._root


def test_search_widens_past_the_focused_window():
    """The bug: 'click the video' searched only Discord, because Discord had focus."""
    discord = _Window("Lounge - Discord", [_Element("Show Members", 300, "ButtonControl")])
    brave = _Window(
        "B-A-I-R-A-N song - YouTube - Brave",
        [_Element("B-A-I-R-A-N song - YouTube", 400, "TabItemControl")],
    )
    auto = _Auto(foreground=discord, others=[brave])

    root, title, pairs = screen_skills._search(
        auto, None, "b-a-i-r-a-n song", None, 20
    )

    assert pairs, "should have widened past the focused window"
    assert title == "B-A-I-R-A-N song - YouTube - Brave"
    assert root is brave
    assert pairs[0][0]["name"] == "B-A-I-R-A-N song - YouTube"


def test_search_prefers_the_focused_window_when_it_matches():
    """Widening must not override something right in front of the user."""
    focused = _Window("Editor", [_Element("Save", 300, "ButtonControl")])
    other = _Window("Other", [_Element("Save", 400, "ButtonControl")])
    auto = _Auto(foreground=focused, others=[other])

    root, title, pairs = screen_skills._search(auto, None, "save", None, 20)

    assert root is focused and title == "Editor"


def test_an_explicit_window_is_not_widened_past():
    """Naming a window means that window — silently using another would be wrong."""
    auto = _Auto(foreground=_Window("A", []), others=[_Window("B", [])])

    def _missing(searchDepth, SubName):  # noqa: N803 - matches the uiautomation API
        class _Absent:
            def Exists(self, maxSearchSeconds):  # noqa: N803
                return False

        return _Absent()

    auto.WindowControl = _missing
    with pytest.raises(Exception, match="no open window matching"):
        screen_skills._search(auto, "Notepad", "anything", None, 20)
