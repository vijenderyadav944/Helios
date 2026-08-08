"""Reading what is actually on screen, via UI Automation.

A screenshot tells a model what the screen *looks* like; UI Automation tells it what
the screen *is* — the accessibility tree, with every button, link and field named and
positioned. Clicking a named element is reliable in a way that clicking coordinates
guessed from an image is not, and it survives the window moving.

Browsers expose their page content through this tree too, so "the first YouTube result"
is findable without a separate browser driver.

Reading is level 1 and changes nothing. Acting on what is found goes through the input
skills, which are level 2 and irreversible, so they always confirm.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from typing import Any

from helios.skills.registry import SkillError, skill

log = logging.getLogger(__name__)

MAX_ELEMENTS = 60
MAX_DEPTH = 26

# The control types worth surfacing. The full tree is mostly layout scaffolding, and
# handing a model 4000 panes and groups buries the handful of things it can act on.
INTERESTING = {
    "ButtonControl", "HyperlinkControl", "EditControl", "ListItemControl",
    "MenuItemControl", "TabItemControl", "CheckBoxControl", "RadioButtonControl",
    "ComboBoxControl", "TreeItemControl", "TextControl", "ImageControl",
    "DocumentControl", "SplitButtonControl",
}


def _uia() -> Any:
    try:
        import uiautomation
    except ImportError as exc:
        raise SkillError(
            "reading on-screen elements needs the uiautomation package — "
            "run `pip install uiautomation`"
        ) from exc
    return uiautomation


def _desktop() -> tuple[int, int, int, int]:
    from helios.skills.input import _prepare

    return _prepare()


def _on_screen(x: float, y: float) -> bool:
    """Is this point somewhere a click could actually land?

    A long page reports elements below the fold in document space — a YouTube result
    can come back at y=8196 on a 1080-pixel screen. Those are real elements, but they
    are not clickable where they currently are.
    """
    left, top, width, height = _desktop()
    return left <= x < left + width and top <= y < top + height


def _describe(element: Any) -> dict[str, Any] | None:
    """One element as a clickable target, or None if it cannot be acted on."""
    try:
        rect = element.BoundingRectangle
        if rect is None or rect.width() <= 0 or rect.height() <= 0:
            return None  # collapsed
        name = (element.Name or "").strip()
        if not name:
            return None  # unnamed elements cannot be referred to
        x, y = rect.xcenter(), rect.ycenter()
        return {
            "name": name[:160],
            "type": element.ControlTypeName,
            "x": x,
            "y": y,
            "width": rect.width(),
            "height": rect.height(),
            "enabled": bool(element.IsEnabled),
            # Off-screen elements are still worth reporting — they can be scrolled to —
            # but a caller must not click them where they say they are.
            "onScreen": _on_screen(x, y),
        }
    except Exception:
        # A window can close mid-walk; that is normal, not an error worth raising.
        return None


# Window and browser furniture. It sits near the root of every tree, it is always on
# screen, and it is never what someone means by "the first result". Ranked equally with
# page content it wins on both counts and fills the whole limit — which is exactly what
# happened when a YouTube results page came back as sixty tabs and Close buttons.
_CHROME_TYPES = {"TabItemControl", "TitleBarControl"}
_CHROME_NAMES = {
    "close", "minimise", "minimize", "maximise", "maximize", "restore", "new tab",
    "tab search", "back", "forward", "reload", "refresh", "home", "stop",
    "bookmark this tab", "extensions", "downloads", "profile", "system menu",
    "application", "more", "search tabs", "show sidebar", "app menu",
}
_CHROME_PREFIXES = ("close ", "open gemini", "customise and control", "customize and control")

# The page's own furniture — how it is operated, rather than what it contains. Without
# these, "play the first one" on a YouTube page resolves to "Account menu".
_FURNITURE_NAMES = {
    "account menu", "more actions", "description", "comments", "share", "download",
    "save to playlist", "subscribe", "settings", "next", "previous", "verified", "new",
    "members only", "autoplay is off", "autoplay is on", "theater mode", "mute",
    "unmute", "more", "...more", "…", "skip", "like", "dislike", "notifications",
    "search", "sign in", "guide", "create", "filters", "shorts", "home", "explore",
    "youtube home", "search with your voice", "search with your camera", "skip navigation",
}
_FURNITURE_PREFIXES = (
    "play (", "pause (", "seek ", "subtitles/closed captions", "full screen",
    "theater mode", "miniplayer", "next (", "previous (", "avatar image",
    "youtube video player", "subscribe to ",
)

# Links and list items are what a page is *about*; buttons and labels are how it is
# worked. On a results page the titles are links and the controls are buttons, so this
# is what makes "the first one" mean the first result.
_PRIMARY_TYPES = {
    "HyperlinkControl", "ListItemControl", "TreeItemControl", "MenuItemControl",
}


def _is_chrome(described: dict[str, Any]) -> bool:
    """Window or page furniture — present regardless of what the page is showing."""
    if described["type"] in _CHROME_TYPES:
        return True
    name = described["name"].strip().lower()
    if name in _CHROME_NAMES or name.startswith(_CHROME_PREFIXES):
        return True
    return name in _FURNITURE_NAMES or name.startswith(_FURNITURE_PREFIXES)


def _is_primary(described: dict[str, Any]) -> bool:
    return described["type"] in _PRIMARY_TYPES and not _is_chrome(described)


def _collect(
    root: Any, needle: str, control_type: str | None, limit: int
) -> list[tuple[dict[str, Any], Any]]:
    """Walk the tree, keeping each match alongside the element it came from.

    The element itself is kept because clicking may first need to scroll it into view,
    and that is a call on the element, not something a coordinate can do.
    """
    found: list[tuple[dict[str, Any], Any]] = []
    stack = [(root, 0)]
    # Gather well beyond the limit before ranking. Page content lives deep inside the
    # document node while chrome sits near the root, so a budget that stops early never
    # reaches the thing the user actually asked about.
    budget = max(limit * 12, 400)

    while stack and len(found) < budget:
        node, depth = stack.pop()
        if depth > MAX_DEPTH:
            continue

        try:
            children = node.GetChildren()
        except Exception:
            continue

        for child in children:
            described = _describe(child)
            if described is not None:
                matches_type = (
                    control_type is None
                    or control_type.lower() in described["type"].lower()
                )
                matches_name = not needle or needle in described["name"].lower()
                if matches_type and matches_name and described["type"] in INTERESTING:
                    found.append((described, child))
            stack.append((child, depth + 1))

    return _rank(found, needle, limit)


def _rank(
    found: list[tuple[dict[str, Any], Any]], needle: str, limit: int
) -> list[tuple[dict[str, Any], Any]]:
    """Choose which matches to keep, then put them in an order that means something.

    Two separate jobs. Choosing keeps what is visible and what is page content ahead of
    window furniture. Ordering is reading order — top to bottom, then left to right —
    so that "the first result" and "the third one" refer to what the user would count.
    """
    # The same result usually appears several times over — as a link, as its own text
    # node, and again with a duration or view count appended. To a person that is one
    # thing, and it should cost one slot. Keep the richest version of each.
    best: dict[tuple[str, int], tuple[dict[str, Any], Any]] = {}
    for described, element in found:
        name = described["name"].strip()
        if not name:
            continue
        # Band the row so a label and its link, a pixel or two apart, collapse together.
        key = (name[:40].lower(), described["y"] // 24)
        previous = best.get(key)
        if previous is None or _richer(described, previous[0]):
            best[key] = (described, element)
    unique = list(best.values())

    def keep_priority(pair: tuple[dict[str, Any], Any]) -> tuple:
        described = pair[0]
        name = described["name"].strip().lower()
        rank = (not described["onScreen"], _is_chrome(described), not _is_primary(described))
        if needle:
            # A closer match to what was asked for beats mere visibility.
            return (not (name == needle), not name.startswith(needle), *rank, len(name))
        return rank

    kept = sorted(unique, key=keep_priority)[:limit]

    if needle:
        # The caller named something; best match first is the useful order.
        return kept
    # Nothing named — this is "what is on screen". Real results first, each group in
    # reading order, so "the first one" and "the fourth one" count what a person counts.
    return sorted(
        kept,
        key=lambda pair: (
            _is_chrome(pair[0]),
            not _is_primary(pair[0]),
            pair[0]["y"],
            pair[0]["x"],
        ),
    )


def _richer(candidate: dict[str, Any], incumbent: dict[str, Any]) -> bool:
    """Between two views of the same thing, keep the one that is more use to click."""
    if _is_primary(candidate) != _is_primary(incumbent):
        return _is_primary(candidate)
    return len(candidate["name"]) > len(incumbent["name"])


def _walk(root: Any, needle: str, control_type: str | None, limit: int) -> list[dict[str, Any]]:
    return [described for described, _ in _collect(root, needle, control_type, limit)]


def _title(node: Any) -> str:
    try:
        return node.Name or ""
    except Exception:
        return ""


def _roots(auto: Any, window: str | None) -> list[Any]:
    """Windows to search, in priority order.

    "Click the video" means anywhere on screen, not just in whatever happens to have
    focus — and when Helios is asked by voice, the focused window is usually something
    else entirely. So the foreground is tried first, then every other top-level window.
    """
    if window:
        target = auto.WindowControl(searchDepth=2, SubName=window)
        if not target.Exists(maxSearchSeconds=2):
            raise SkillError(f"no open window matching '{window}'")
        return [target]

    roots: list[Any] = []
    foreground = auto.GetForegroundControl()
    if foreground is not None:
        roots.append(foreground)

    try:
        for child in auto.GetRootControl().GetChildren():
            if _title(child).strip() and not any(child is r for r in roots):
                roots.append(child)
    except Exception:
        log.debug("could not enumerate top-level windows")

    if not roots:
        raise SkillError("could not read any window")
    return roots


def _search(
    auto: Any, window: str | None, needle: str, control_type: str | None, limit: int
) -> tuple[Any, str, list[tuple[dict[str, Any], Any]]]:
    """Find matches, widening from the focused window to the whole desktop."""
    roots = _roots(auto, window)

    # The foreground first: if what was asked for is right there, stop.
    for root in roots:
        pairs = _collect(root, needle, control_type, limit)
        if pairs:
            return root, _title(root), pairs

    return roots[0], _title(roots[0]), []


def _activate(root: Any) -> bool:
    """Bring a window forward before clicking in it.

    Clicking a background window's coordinates usually just focuses it — the click is
    consumed by the activation and never reaches the link. Raising it first means the
    click does what it says.
    """
    try:
        if root.IsTopmost() or root.GetWindowPattern() is None:
            pass
    except Exception:
        pass
    for method in ("SetActive", "SetTopmost", "SetFocus"):
        try:
            getattr(root, method)()
            time.sleep(0.35)
            return True
        except Exception:
            continue
    return False


@skill(
    name="focus_window",
    capability="input.navigate",
    description=(
        "Bring a window to the front by its title — a browser, a player, any app "
        "already running behind something else. Use this when the user refers to "
        "something 'in the background' or asks you to switch to an app that is open. "
        "Matching is on part of the title, so 'brave' or 'youtube' is enough."
    ),
    parameters={
        "title": {
            "type": "string",
            "description": "Part of the window's title, case-insensitive",
        }
    },
    required=("title",),
    summarise=lambda a: f"Bring '{a.get('title')}' to the front",
)
async def focus_window(title: str) -> dict[str, Any]:
    """Raise a window. There was no way to do this at all, so "open the browser that is
    running in the background" had no tool behind it and simply failed."""
    needle = (title or "").strip().lower()
    if not needle:
        raise SkillError("no window title given")

    auto = _uia()

    def _run() -> dict[str, Any]:
        with auto.UIAutomationInitializerInThread(debug=False):
            candidates = []
            for root in _roots(auto, None):
                name = _title(root)
                if name and needle in name.lower():
                    candidates.append((root, name))

            if not candidates:
                open_titles = [t for t in (_title(r) for r in _roots(auto, None)) if t]
                raise SkillError(
                    f"no open window matches '{title}'. Open windows: "
                    + (", ".join(open_titles[:8]) or "none readable")
                )

            root, name = candidates[0]
            raised = _activate(root)
            if not raised:
                raise SkillError(
                    f"found '{name}' but Windows refused to bring it forward — it may "
                    f"be minimised to the tray or owned by another desktop"
                )
            return {"focused": name, "matched": len(candidates)}

    return await asyncio.to_thread(_run)


@skill(
    name="find_elements",
    capability="screen.inspect",
    description=(
        "List the things on screen that can be clicked — buttons, links, video results, "
        "text fields — with their names and coordinates. Use this before clicking, so "
        "the click targets something real rather than a guessed position. Narrow it "
        "with `contains` when you know roughly what you are looking for."
    ),
    parameters={
        "contains": {
            "type": "string",
            "description": "Only elements whose name contains this (case-insensitive)",
        },
        "control_type": {
            "type": "string",
            "description": "Filter by kind: Button, Hyperlink, Edit, ListItem, MenuItem",
        },
        "window": {
            "type": "string",
            "description": "Search inside this window only. Omit for the active window.",
        },
    },
    summarise=lambda a: (
        f"Read on-screen elements matching '{a['contains']}'"
        if a.get("contains")
        else "Read the on-screen elements"
    ),
)
async def find_elements(
    contains: str | None = None,
    control_type: str | None = None,
    window: str | None = None,
) -> dict[str, Any]:
    auto = _uia()
    needle = (contains or "").strip().lower()

    def _run() -> dict[str, Any]:
        # UI Automation is COM, and this runs on a thread-pool thread where nobody has
        # called CoInitialize. Without this the whole tree is simply unreadable.
        with auto.UIAutomationInitializerInThread(debug=False):
            title, pairs = _settled(auto, window, needle, control_type)
            elements = [described for described, _ in pairs]
            for element in elements:
                element.update(_annotate(element["name"]))
            _attach_loose_facts(elements)
            return {
                "window": title,
                "count": len(elements),
                "elements": elements,
                "truncated": len(elements) >= MAX_ELEMENTS,
                "pageContent": sum(1 for e in elements if not _is_chrome(e)),
            }

    return await asyncio.to_thread(_run)


# Accessibility names on a results page carry more than a title — YouTube folds the
# view count, the age and the length into the same string. Pulling them out as fields
# lets the model compare candidates on evidence ("6.6M views, 4 minutes, official
# channel") instead of guessing from wording alone.
_VIEWS = re.compile(r"([\d.,]+)\s*([KMB])?\s*views?", re.I)
# One unit at a time, summed. A single pattern with every part optional matches the
# empty string at position 0 and reports nothing, which is how "4 minutes, 54 seconds"
# came back with no duration at all.
_UNIT = re.compile(r"(\d+)\s*(hours?|minutes?|seconds?)\b", re.I)
_UNIT_SECONDS = {"h": 3600, "m": 60, "s": 1}
_CLOCK = re.compile(r"\b(\d{1,2}):(\d{2})(?::(\d{2}))?\b")
_AGE = re.compile(r"\b(\d+)\s*(second|minute|hour|day|week|month|year)s?\s*ago\b", re.I)
# The words channels put on the canonical upload, as opposed to a fan re-upload.
_OFFICIAL = re.compile(r"\b(?:official|vevo|records|music\s+video|verified)\b", re.I)
_SCALE = {"k": 1_000, "m": 1_000_000, "b": 1_000_000_000}


def _annotate(name: str) -> dict[str, Any]:
    """Facts hiding inside an accessibility name, pulled out so they can be compared."""
    facts: dict[str, Any] = {}

    match = _VIEWS.search(name)
    if match:
        try:
            count = float(match.group(1).replace(",", ""))
            facts["views"] = int(count * _SCALE.get((match.group(2) or "").lower(), 1))
        except ValueError:
            pass

    clock = _CLOCK.search(name)
    if clock:
        parts = [int(p) for p in clock.groups() if p is not None]
        facts["seconds"] = (
            parts[0] * 3600 + parts[1] * 60 + parts[2] if len(parts) == 3
            else parts[0] * 60 + parts[1]
        )
    else:
        total = sum(
            int(value) * _UNIT_SECONDS[unit[0].lower()]
            for value, unit in _UNIT.findall(name)
        )
        if total:
            facts["seconds"] = total

    age = _AGE.search(name)
    if age:
        facts["age"] = f"{age.group(1)} {age.group(2)}s ago"
    if _OFFICIAL.search(name):
        facts["looksOfficial"] = True
    return facts


# A node that is nothing but a statistic: "272M views", "5 months ago". YouTube renders
# these beside the title rather than inside it, so on their own they are noise — and the
# title they belong to has no view count without them.
_BARE_FACT = re.compile(r"^\s*(?:[\d.,]+\s*[KMB]?\s*views?|\d+\s*\w+\s*ago)\s*$", re.I)

# How far a statistic may sit from its title and still belong to it. A results row is
# roughly this tall; anything further away is a different video.
FACT_PROXIMITY = 140
# How far left or right, too. Results are columns; this keeps a number with its title.
FACT_COLUMN = 220


def _attach_loose_facts(elements: list[dict[str, Any]]) -> None:
    """Fold standalone statistics into the result they describe.

    Without this the model sees "Bairan (Official Video)" and, separately and
    unattached, "272M views" — and cannot tell which of six results the number is for.
    Comparing candidates on view count only works once the number is on the candidate.
    """
    loose = [
        element
        for element in elements
        if _BARE_FACT.match(element["name"]) and (element.get("views") or element.get("age"))
    ]
    if not loose:
        return

    # Only a clickable result can own a view count. Without this restriction the
    # nearest neighbour on a watch page turned out to be "Live chat replay", which
    # duly acquired the video's 272M views — a confident, useless fact.
    targets = [
        element
        for element in elements
        if _is_primary(element) and not _BARE_FACT.match(element["name"])
    ]
    for fact in loose:
        # Nearest title on the same row or just above it — the reading order a person
        # would use to decide which number goes with which video.
        candidates = [
            target
            for target in targets
            if 0 <= fact["y"] - target["y"] <= FACT_PROXIMITY
            # ...and in the same column. A results row stacks title over statistics at
            # the same left edge; a number that is merely *near* something vertically
            # is as likely to belong to a sidebar item, which is how a recommendation
            # ended up claiming the main video's 272M views.
            and abs(fact["x"] - target["x"]) <= FACT_COLUMN
        ]
        if not candidates:
            continue
        owner = min(candidates, key=lambda t: (fact["y"] - t["y"], abs(fact["x"] - t["x"])))
        for key in ("views", "age"):
            if key in fact and key not in owner:
                owner[key] = fact[key]


# A page mid-render exposes its window furniture long before its content. Asked right
# after a search, UI Automation truthfully reports a tab strip and nothing else — and
# Helios then tells the user the results "didn't load", when they were a second away.
SETTLE_ATTEMPTS = 6
SETTLE_PAUSE = 0.6


def _settled(
    auto: Any, window: str | None, needle: str, control_type: str | None
) -> tuple[str, list[tuple[dict[str, Any], Any]]]:
    """Read the screen, giving a loading page a moment to actually produce content.

    Stops as soon as real content appears, so a page that is already settled costs
    nothing. Only an empty or chrome-only reading is worth waiting on: those are the
    two shapes a half-rendered page takes.
    """
    title, pairs = "", []
    for attempt in range(SETTLE_ATTEMPTS):
        _, title, pairs = _search(auto, window, needle, control_type, MAX_ELEMENTS)
        if any(not _is_chrome(described) for described, _ in pairs):
            return title, pairs
        if attempt == 0:
            log.debug("nothing but window furniture in %r — waiting for it to render", title)
        time.sleep(SETTLE_PAUSE)

    log.info(
        "%r still shows no page content after %.1fs",
        title,
        SETTLE_ATTEMPTS * SETTLE_PAUSE,
    )
    return title, pairs


# Clicking is harmless; clicking *this* is not. These are the labels behind which sits
# something you cannot take back — money moving, an account going away, a file being
# destroyed. Everything else (a video, a link, a search result, a play button) goes
# through at level 1 without interrupting anyone.
_RISKY_TARGET = re.compile(
    r"\b(?:"
    r"delete|remove|erase|wipe|destroy|permanently|"
    r"uninstall|reset|restore\s+factory|format|"
    r"buy|purchase|pay|checkout|order|subscribe|upgrade|renew|billing|"
    r"confirm|proceed|accept|agree|authorise|authorize|"
    r"send|post|publish|submit|share|"
    r"deactivate|close\s+account|cancel\s+(?:subscription|plan)|"
    r"sign\s+out|log\s+out|revoke|disable|"
    r"allow|grant|install|trust|"
    r"unfriend|unfollow|block|report"
    r")\b",
    re.I,
)


def _risky(name: str) -> bool:
    """Is this the kind of thing that should be confirmed before it is clicked?"""
    return bool(_RISKY_TARGET.search(name))


@skill(
    name="click_element",
    # Level 1. Clicking a named thing on screen is how you use a computer, and a
    # confirmation for every video and link is what trains people to approve without
    # reading — which is precisely what makes the level 3 and 4 prompts worthless.
    # Targets that look irreversible are escalated below, one at a time.
    capability="input.navigate",
    description=(
        "Find something on screen by its name and click it — a button, a link, a video "
        "in a list of results. Prefer this over `click`: it targets a named thing, so "
        "it does not depend on the window being where it was a moment ago."
    ),
    parameters={
        "name": {
            "type": "string",
            "description": "Text of the element, or enough of it to identify it",
        },
        "control_type": {
            "type": "string",
            "description": "Narrow it: Button, Hyperlink, ListItem, MenuItem",
        },
        "window": {"type": "string", "description": "Window to search in"},
        "index": {
            "type": "integer",
            "description": "Which match, when several fit. 0 is the first.",
        },
    },
    required=("name",),
    summarise=lambda a: f"Click '{a.get('name')}' on screen",
)
async def click_element(
    name: str,
    control_type: str | None = None,
    window: str | None = None,
    index: int = 0,
) -> dict[str, Any]:
    from helios.skills.input import click as click_at

    if not name.strip():
        raise SkillError("no element name given")

    auto = _uia()
    needle = name.strip().lower()

    def _locate() -> dict[str, Any]:
        with auto.UIAutomationInitializerInThread(debug=False):
            root, found_in, pairs = _search(auto, window, needle, control_type, MAX_ELEMENTS)
            usable = [(d, e) for d, e in pairs if d["enabled"]]

            # Same race as find_elements: asked to click a search result the instant
            # the search was submitted, the target genuinely is not there yet. Give the
            # page the same chance to render before declaring the thing missing.
            for _ in range(SETTLE_ATTEMPTS):
                if usable:
                    break
                time.sleep(SETTLE_PAUSE)
                root, found_in, pairs = _search(
                    auto, window, needle, control_type, MAX_ELEMENTS
                )
                usable = [(d, e) for d, e in pairs if d["enabled"]]

            if not usable:
                # List what is actually around without the type filter — saying
                # "nothing named" because no *Hyperlink* matched is misleading when
                # the window is full of buttons.
                roots = _roots(auto, window)
                nearby = _walk(roots[0], "", None, 8)
                seen = ", ".join(e["name"] for e in nearby[:6]) or "nothing named"
                where = f"'{window}'" if window else f"any window (looked in {found_in!r} first)"
                raise SkillError(
                    f"could not find '{name}' in {where}. Nearby: {seen}"
                )
            if index >= len(usable):
                raise SkillError(
                    f"only {len(usable)} matches for '{name}', so there is no #{index}"
                )

            described, element = usable[index]

            # Raise the window before doing anything else — both the scroll and the
            # click behave differently in a background window, and positions can shift
            # once it comes forward.
            raised = _activate(root)
            if raised:
                described = _describe(element) or described

            # A long page reports results below the fold in document space, far outside
            # the screen. Scrolling the element into view is what turns "I found it but
            # cannot click it" into a click.
            scrolled = False
            if not described["onScreen"]:
                for attempt in (0, 1):
                    try:
                        element.GetScrollItemPattern().ScrollIntoView()
                    except Exception:
                        try:
                            element.SetFocus()  # fallback: focus usually scrolls too
                        except Exception:
                            break
                    time.sleep(0.45)
                    refreshed = _describe(element)
                    if refreshed and refreshed["onScreen"]:
                        described, scrolled = refreshed, True
                        break
                    if attempt == 1:
                        break

            if not described["onScreen"]:
                raise SkillError(
                    f"'{described['name'][:60]}' is on the page but scrolled out of "
                    f"view at y={described['y']}, and it would not scroll into view. "
                    f"Try scrolling first, then clicking."
                )

            return {**described, "scrolled": scrolled, "window": found_in, "raised": raised}

    target = await asyncio.to_thread(_locate)

    # The target is only known once it has been found, so the risk check happens here
    # rather than at the gate. A video or a link goes straight through; something that
    # reads as irreversible asks first, naming what it is about to press.
    if _risky(target["name"]):
        from helios.permissions import ActionRequest, permission_engine as engine

        async def _guarded() -> None:
            await click_at(x=target["x"], y=target["y"])

        await engine.execute(
            ActionRequest(
                capability="input.control",
                actor="vision",
                summary=f"Click '{target['name'][:70]}' in {target['window'][:40]}",
                detail={"reason": "the label suggests this cannot be undone"},
            ),
            _guarded,
        )
    else:
        # One code path for input means one place where the audit record is written.
        await click_at(x=target["x"], y=target["y"])

    return {
        "clicked": target["name"],
        "type": target["type"],
        "at": [target["x"], target["y"]],
        "window": target["window"],
        "scrolledIntoView": target["scrolled"],
        "broughtToFront": target["raised"],
    }


# Shell and helper windows that are always open and never what anyone means by
# "what am I looking at".
NOISE_PROCESSES = {
    "explorer.exe", "textinputhost.exe", "applicationframehost.exe",
    "shellexperiencehost.exe", "searchhost.exe", "startmenuexperiencehost.exe",
    "nvidia overlay.exe", "rog.hooklib.exe", "ashotplugctrl.exe",
    "systemsettings.exe", "lockapp.exe", "widgets.exe",
}
NOISE_TITLES = {
    "program manager", "windows input experience", "settings", "nvidia geforce overlay",
    "hook config center window", "ashotplugctrl",
}

# Things people watch, listen to, read or play — the windows a question about "what am
# I doing" is nearly always about.
MEDIA_PROCESSES = {
    "brave.exe", "chrome.exe", "msedge.exe", "firefox.exe", "opera.exe", "vivaldi.exe",
    "vlc.exe", "mpc-hc64.exe", "mpv.exe", "potplayermini64.exe", "spotify.exe",
    "netflix.exe", "primevideo.exe", "wmplayer.exe", "movies & tv.exe",
}
MEDIA_HINTS = (
    "youtube", "netflix", "prime video", "disney", "hotstar", "spotify", "twitch",
    "vlc", "mpv", "hulu", "jiocinema", "sonyliv", "zee5", "- vlc", "plex", "crunchyroll",
)


def _is_noise(window: dict[str, Any]) -> bool:
    return (
        (window.get("process") or "").lower() in NOISE_PROCESSES
        or (window.get("title") or "").strip().lower() in NOISE_TITLES
    )


def _media_score(window: dict[str, Any]) -> int:
    """How likely this window is the thing the user is actually watching."""
    title = (window.get("title") or "").lower()
    process = (window.get("process") or "").lower()
    score = 0
    if any(hint in title for hint in MEDIA_HINTS):
        score += 3
    if process in MEDIA_PROCESSES:
        score += 2
    if window.get("foreground"):
        score += 1
    return score


@skill(
    name="describe_screen",
    capability="screen.inspect",
    description=(
        "Find out what the user is actually doing right now — what they are watching, "
        "reading or playing. Call this for any question like 'what am I watching', "
        "'what is this', or 'what am I doing'. It looks across every open window, not "
        "just the focused one, because when the user asks you a question the focused "
        "window is often Helios itself rather than the thing they mean."
    ),
    parameters={
        "read_text": {
            "type": "boolean",
            "description": "Also read the content of the most relevant window (default true)",
        }
    },
    summarise=lambda _: "Look at what is open on screen",
)
async def describe_screen(read_text: bool = True) -> dict[str, Any]:
    from helios.skills.desktop import list_windows

    listing = await list_windows()
    windows = [w for w in listing.get("windows", []) if not _is_noise(w)]

    ranked = sorted(windows, key=_media_score, reverse=True)
    likely = ranked[0] if ranked and _media_score(ranked[0]) >= 2 else None

    result: dict[str, Any] = {
        "foreground": listing.get("foreground"),
        "windows": [
            {"title": w["title"], "app": w["process"], "focused": w["foreground"]}
            for w in windows
        ],
        "likelyContent": (
            {"title": likely["title"], "app": likely["process"]} if likely else None
        ),
    }

    if read_text and likely:
        try:
            text = await read_screen_text(window=likely["title"][:40])
            result["content"] = text["lines"][:30]
        except SkillError as exc:
            result["content"] = None
            result["contentError"] = str(exc)

    return result


@skill(
    name="read_screen_text",
    capability="screen.inspect",
    description=(
        "Read the visible text of the active window through the accessibility tree — "
        "faster and more accurate than a screenshot, and it needs no vision model."
    ),
    parameters={"window": {"type": "string", "description": "Window to read. Omit for active."}},
    summarise=lambda a: f"Read the text of {a.get('window') or 'the active window'}",
)
async def read_screen_text(window: str | None = None) -> dict[str, Any]:
    result = await find_elements(window=window)
    lines: list[str] = []
    seen: set[str] = set()
    for element in result["elements"]:
        text = element["name"]
        if text not in seen:
            seen.add(text)
            lines.append(text)
    return {"window": result["window"], "lines": lines[:80]}
