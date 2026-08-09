r"""Mouse and keyboard control.

Driven through Win32 `SendInput` over ctypes — no dependency, and the events are
indistinguishable from real ones, so applications that ignore synthetic messages
(browsers among them) still respond.

Two design decisions worth stating:

**Clicking is irreversible.** There is no undo for a click, and a click at the wrong
coordinates can hit "Delete" in a dialog the model never saw. So `input.control` is
marked irreversible, which means the permission engine always confirms it — and the
confirmation names what is being clicked, not just where, whenever the caller knows.

**Coordinates are checked against the actual desktop.** A model that hallucinates
(9999, 9999) should get an error, not a click that lands somewhere unintended.
"""

from __future__ import annotations

import asyncio
import ctypes
import logging
import sys
import time
from ctypes import wintypes
from typing import Any

from helios.skills.registry import SkillError, skill

log = logging.getLogger(__name__)

# Between synthetic events. Zero delay makes some applications drop them entirely —
# they debounce input that arrives faster than a human hand could produce it.
STEP_DELAY = 0.012
MAX_TEXT = 4000


def _require_windows() -> None:
    if sys.platform != "win32":
        raise SkillError("desktop input control is only available on Windows")


# ---- Win32 plumbing --------------------------------------------------------

INPUT_MOUSE, INPUT_KEYBOARD = 0, 1

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_ABSOLUTE = 0x8000
MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP = 0x0002, 0x0004
MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP = 0x0008, 0x0010
MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP = 0x0020, 0x0040
MOUSEEVENTF_WHEEL, MOUSEEVENTF_HWHEEL = 0x0800, 0x1000

KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004

SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN = 76, 77
SM_CXVIRTUALSCREEN, SM_CYVIRTUALSCREEN = 78, 79

# Virtual-key codes for the keys people name out loud.
# Media transport keys. Windows routes these to whichever application is playing, so
# they control Spotify, YouTube in a browser, VLC and anything else without needing to
# find that app's window or read its interface at all.
MEDIA_KEYS: dict[str, int] = {
    "playpause": 0xB3,
    "play": 0xB3,
    "pause": 0xB3,
    "next": 0xB0,
    "nexttrack": 0xB0,
    "previous": 0xB1,
    "prev": 0xB1,
    "previoustrack": 0xB1,
    "stop": 0xB2,
    "mute": 0xAD,
    "volumeup": 0xAF,
    "volumedown": 0xAE,
}

# Players advertise the current track in their window title and revert to a plain name
# when nothing is playing — Spotify sits at "Spotify Premium" until it starts, then
# becomes "Song • Artist". That difference is the cheapest honest answer to "is it
# actually playing?", and it needs no extra permission because the title is already
# readable at level 0.
_PLAYER_PROCESSES = {
    "spotify.exe", "vlc.exe", "musicbee.exe", "foobar2000.exe", "itunes.exe",
    "applemusic.exe", "wmplayer.exe", "aimp.exe", "winamp.exe", "deezer.exe",
    "tidal.exe", "youtubemusic.exe",
}
# Titles that mean "open but idle". Anything else in a player window is a track.
_IDLE_TITLES = {
    "spotify", "spotify premium", "spotify free", "vlc media player", "vlc",
    "musicbee", "foobar2000", "itunes", "apple music", "windows media player",
    "aimp", "winamp", "deezer", "tidal", "youtube music", "advertisement",
}


# Browsers play media constantly but never say so in the title, so they cannot be
# treated as evidence either way — only as a reason not to claim silence.
_BROWSER_PROCESSES = {
    "brave.exe", "chrome.exe", "msedge.exe", "firefox.exe", "opera.exe",
    "vivaldi.exe", "arc.exe", "zen.exe",
}
_MEDIA_SITES = ("youtube", "spotify", "soundcloud", "netflix", "prime video", "hotstar",
                "jiocinema", "twitch", "vimeo", "apple music", "gaana", "wynk")


def browser_media_present() -> bool:
    """Is a browser sitting on something that plays? Not proof it is playing."""
    return any(
        any(site in title.lower() for site in _MEDIA_SITES)
        for title in _window_titles(_BROWSER_PROCESSES)
    )


def now_playing() -> str | None:
    """What is playing right now, from the players' own window titles.

    Returns None when nothing is. Deliberately conservative: an unrecognised title in
    a player window counts as a track, but a player sitting on its own name does not.
    """
    titles = _window_titles(_PLAYER_PROCESSES, skip_idle=True)
    return titles[0] if titles else None


def _window_titles(processes: set[str], *, skip_idle: bool = False) -> list[str]:
    """Visible window titles belonging to any of the named processes.

    ctypes rather than pywin32: user32 is already a dependency of everything else in
    this module, and reading a window title is not worth a new package.
    """
    if sys.platform != "win32":
        return []
    try:
        import psutil
    except ImportError:
        return []

    user32 = ctypes.windll.user32
    found: list[str] = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
    def _visit(handle: int, _: int) -> bool:
        if not user32.IsWindowVisible(handle):
            return True
        length = user32.GetWindowTextLengthW(handle)
        if length <= 0:
            return True
        buffer = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(handle, buffer, length + 1)
        title = buffer.value.strip()
        if not title or (skip_idle and title.lower() in _IDLE_TITLES):
            return True
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(handle, ctypes.byref(pid))
        try:
            name = psutil.Process(pid.value).name().lower()
        except Exception:
            return True
        if name in processes:
            found.append(title)
        return True

    try:
        user32.EnumWindows(_visit, 0)
    except Exception:
        return []
    return found

KEYS: dict[str, int] = {
    "enter": 0x0D, "return": 0x0D, "tab": 0x09, "escape": 0x1B, "esc": 0x1B,
    "space": 0x20, "backspace": 0x08, "delete": 0x2E, "del": 0x2E, "insert": 0x2D,
    # Punctuation keys, needed by the everyday shortcuts: ctrl+plus / ctrl+minus zoom,
    # win+period opens the emoji picker. Missing, a recipe using them fails at the
    # moment of use rather than when it was written.
    "plus": 0xBB, "equals": 0xBB, "minus": 0xBD, "hyphen": 0xBD,
    "period": 0xBE, "dot": 0xBE, "comma": 0xBC,
    "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22,
    "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
    "ctrl": 0x11, "control": 0x11, "alt": 0x12, "shift": 0x10, "win": 0x5B,
    **{f"f{i}": 0x6F + i for i in range(1, 13)},
    **{c: ord(c.upper()) for c in "abcdefghijklmnopqrstuvwxyz0123456789"},
    **MEDIA_KEYS,
}


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG), ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD), ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]


class _UNION(ctypes.Union):
    _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT)]


class _INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _UNION)]


def _send(*events: _INPUT) -> None:
    count = len(events)
    array = (_INPUT * count)(*events)
    sent = ctypes.windll.user32.SendInput(count, array, ctypes.sizeof(_INPUT))
    if sent != count:
        raise SkillError("Windows rejected the synthetic input event")


_dpi_ready = False


def _prepare() -> tuple[int, int, int, int]:
    """Become DPI-aware and return the virtual desktop bounds.

    Without this, coordinates on a scaled display are silently wrong — a click meant
    for a button lands somewhere else entirely on a 125% monitor.
    """
    global _dpi_ready
    if not _dpi_ready:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)  # per-monitor aware
        except Exception:
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                log.debug("could not set DPI awareness; coordinates may be scaled")
        _dpi_ready = True

    metric = ctypes.windll.user32.GetSystemMetrics
    return (
        metric(SM_XVIRTUALSCREEN), metric(SM_YVIRTUALSCREEN),
        metric(SM_CXVIRTUALSCREEN), metric(SM_CYVIRTUALSCREEN),
    )


def _move_to(x: int, y: int) -> None:
    left, top, width, height = _prepare()
    if not (left <= x < left + width and top <= y < top + height):
        raise SkillError(
            f"({x}, {y}) is outside the desktop, which spans "
            f"{width}x{height} from ({left}, {top})"
        )

    # SendInput's absolute coordinates are normalised to 0..65535 across the virtual
    # desktop, not pixels.
    nx = int((x - left) * 65535 / max(width - 1, 1))
    ny = int((y - top) * 65535 / max(height - 1, 1))
    event = _INPUT(type=INPUT_MOUSE)
    event.mi = _MOUSEINPUT(nx, ny, 0, MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE, 0, None)
    _send(event)


BUTTONS = {
    "left": (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP),
    "right": (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP),
    "middle": (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP),
}


# ---- skills ----------------------------------------------------------------


@skill(
    name="click",
    capability="input.control",
    description=(
        "Click at a screen coordinate. Prefer `click_element`, which finds a thing by "
        "name — use this only when you have coordinates from `find_elements` or a "
        "screenshot you have actually looked at. Never guess coordinates."
    ),
    parameters={
        "x": {"type": "integer", "description": "Horizontal screen coordinate"},
        "y": {"type": "integer", "description": "Vertical screen coordinate"},
        "button": {"type": "string", "enum": ["left", "right", "middle"]},
        "double": {"type": "boolean", "description": "Double-click"},
    },
    required=("x", "y"),
    summarise=lambda a: (
        f"{'Double-click' if a.get('double') else 'Click'} "
        f"{a.get('button', 'left')} at ({a.get('x')}, {a.get('y')})"
    ),
)
async def click(x: int, y: int, button: str = "left", double: bool = False) -> dict[str, Any]:
    _require_windows()
    if button not in BUTTONS:
        raise SkillError(f"button must be one of {', '.join(BUTTONS)}")
    down, up = BUTTONS[button]

    def _run() -> None:
        _move_to(int(x), int(y))
        time.sleep(STEP_DELAY)
        for _ in range(2 if double else 1):
            press = _INPUT(type=INPUT_MOUSE)
            press.mi = _MOUSEINPUT(0, 0, 0, down, 0, None)
            release = _INPUT(type=INPUT_MOUSE)
            release.mi = _MOUSEINPUT(0, 0, 0, up, 0, None)
            _send(press, release)
            time.sleep(STEP_DELAY)

    await asyncio.to_thread(_run)
    return {"clicked": {"x": int(x), "y": int(y)}, "button": button, "double": double}


@skill(
    name="type_text",
    capability="input.control",
    description=(
        "Type text into whatever currently has focus. Click the field first. Sends "
        "real Unicode characters, so accents and symbols work."
    ),
    parameters={"text": {"type": "string", "description": "The text to type"}},
    required=("text",),
    summarise=lambda a: f"Type: {str(a.get('text', ''))[:60]}",
)
async def type_text(text: str) -> dict[str, Any]:
    _require_windows()
    if len(text) > MAX_TEXT:
        raise SkillError(f"that is over {MAX_TEXT} characters — write it to a file instead")

    def _run() -> None:
        for char in text:
            # Unicode scan codes sidestep keyboard-layout differences entirely.
            down = _INPUT(type=INPUT_KEYBOARD)
            down.ki = _KEYBDINPUT(0, ord(char), KEYEVENTF_UNICODE, 0, None)
            up = _INPUT(type=INPUT_KEYBOARD)
            up.ki = _KEYBDINPUT(0, ord(char), KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, 0, None)
            _send(down, up)
            time.sleep(0.004)

    await asyncio.to_thread(_run)
    return {"typed": len(text)}


@skill(
    name="press_keys",
    capability="input.control",
    description=(
        "Press a key or a combination, e.g. 'enter', 'ctrl+t', 'alt+tab', 'ctrl+shift+n'."
    ),
    parameters={"keys": {"type": "string", "description": "Key combination, plus-separated"}},
    required=("keys",),
    summarise=lambda a: f"Press {a.get('keys')}",
)
async def press_keys(keys: str) -> dict[str, Any]:
    _require_windows()
    parts = [p.strip().lower() for p in keys.split("+") if p.strip()]
    if not parts:
        raise SkillError("no keys given")

    codes = []
    for part in parts:
        code = KEYS.get(part)
        if code is None:
            raise SkillError(f"'{part}' is not a key I know — try 'ctrl+t' or 'enter'")
        codes.append(code)

    def _run() -> None:
        # Press in order, release in reverse: that is what a modifier combination is.
        for code in codes:
            event = _INPUT(type=INPUT_KEYBOARD)
            event.ki = _KEYBDINPUT(code, 0, 0, 0, None)
            _send(event)
            time.sleep(STEP_DELAY)
        for code in reversed(codes):
            event = _INPUT(type=INPUT_KEYBOARD)
            event.ki = _KEYBDINPUT(code, 0, KEYEVENTF_KEYUP, 0, None)
            _send(event)
            time.sleep(STEP_DELAY)

    await asyncio.to_thread(_run)
    return {"pressed": "+".join(parts)}


@skill(
    name="scroll",
    capability="input.navigate",
    description="Scroll the window under the cursor. Positive scrolls up, negative down.",
    parameters={
        "amount": {"type": "integer", "description": "Notches; negative scrolls down"},
        "x": {"type": "integer", "description": "Optional: move here first"},
        "y": {"type": "integer", "description": "Optional: move here first"},
    },
    required=("amount",),
    summarise=lambda a: (
        f"Scroll {'up' if int(a.get('amount', 0)) > 0 else 'down'} "
        f"{abs(int(a.get('amount', 0)))} notches"
    ),
)
async def scroll(amount: int, x: int | None = None, y: int | None = None) -> dict[str, Any]:
    _require_windows()
    notches = max(-30, min(30, int(amount)))

    def _run() -> None:
        if x is not None and y is not None:
            _move_to(int(x), int(y))
            time.sleep(STEP_DELAY)
        event = _INPUT(type=INPUT_MOUSE)
        event.mi = _MOUSEINPUT(0, 0, notches * 120, MOUSEEVENTF_WHEEL, 0, None)
        _send(event)

    await asyncio.to_thread(_run)
    return {"scrolled": notches}


@skill(
    name="control_media",
    capability="input.navigate",
    description=(
        "Play, pause, skip or change the volume of whatever is playing — Spotify, a "
        "video in the browser, any player. Windows routes these to the active player, "
        "so this works without finding the app's window or reading its interface."
    ),
    parameters={
        "action": {
            "type": "string",
            "enum": [
                "play", "pause", "playpause", "next", "previous",
                "stop", "mute", "volumeup", "volumedown",
            ],
            "description": "What to do",
        },
        "repeat": {
            "type": "integer",
            "description": "Repeat count, for stepping the volume (default 1)",
        },
    },
    required=("action",),
    summarise=lambda a: (
        f"{a.get('action')} the media player"
        + (f" ({a['repeat']} times)" if int(a.get("repeat", 1) or 1) > 1 else "")
    ),
)
async def control_media(action: str, repeat: int = 1) -> dict[str, Any]:
    _require_windows()
    verb = action.strip().lower().replace(" ", "").replace("_", "")
    code = MEDIA_KEYS.get(verb)
    if code is None:
        raise SkillError(
            f"'{action}' is not a media action — try play, pause, next, previous, "
            f"mute, volumeup or volumedown"
        )

    times = max(1, min(int(repeat or 1), 20))
    before = await asyncio.to_thread(now_playing)

    def _run() -> None:
        for _ in range(times):
            down = _INPUT(type=INPUT_KEYBOARD)
            down.ki = _KEYBDINPUT(code, 0, 0, 0, None)
            up = _INPUT(type=INPUT_KEYBOARD)
            up.ki = _KEYBDINPUT(code, 0, KEYEVENTF_KEYUP, 0, None)
            _send(down, up)
            time.sleep(STEP_DELAY * 2)

    await asyncio.to_thread(_run)

    # Pressing a key is not the same as something happening. A play key sent to an app
    # with no loaded track does nothing at all, and reporting "played" regardless is
    # how Helios came to claim it had started a playlist that never made a sound.
    if verb in {"play", "pause", "playpause", "next", "previous", "stop"}:
        after = None
        for _ in range(6):
            await asyncio.sleep(0.4)
            after = await asyncio.to_thread(now_playing)
            if after != before:
                break

        result = {
            "action": verb,
            "wasPlaying": before,
            "nowPlaying": after,
            "changed": after != before,
            # The one field a caller should believe when reporting back to the user.
            "playing": bool(after),
        }

        # A dedicated player advertises its track in the title, so silence there really
        # does mean silence. A browser does not: the title is the page name whether the
        # video is running or paused. Reporting "nothing is playing" on that basis is a
        # false negative, so say "cannot tell" and let the caller phrase it honestly.
        if not after and await asyncio.to_thread(browser_media_present):
            result["playing"] = None
            result["verified"] = False
            result["note"] = (
                "media in a browser cannot be confirmed from the window title — the "
                "key was sent, but whether the video resumed is unknown from here"
            )
        else:
            result["verified"] = True
        return result
    return {"action": action, "repeated": times}


@skill(
    name="cursor_position",
    capability="screen.read",
    description="Read where the mouse cursor currently is.",
    parameters={},
    summarise=lambda _: "Read the cursor position",
)
async def cursor_position() -> dict[str, Any]:
    _require_windows()

    def _run() -> dict[str, int]:
        _prepare()
        point = wintypes.POINT()
        ctypes.windll.user32.GetCursorPos(ctypes.byref(point))
        return {"x": point.x, "y": point.y}

    return await asyncio.to_thread(_run)


@skill(
    name="screen_size",
    capability="screen.read",
    description="Read the desktop bounds, so coordinates can be checked before clicking.",
    parameters={},
    summarise=lambda _: "Read the screen size",
)
async def screen_size() -> dict[str, Any]:
    _require_windows()

    def _run() -> dict[str, int]:
        left, top, width, height = _prepare()
        return {"left": left, "top": top, "width": width, "height": height}

    return await asyncio.to_thread(_run)
