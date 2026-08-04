"""Desktop skills: what is on screen, opening things, and notifications.

Screen capture is the largest privacy surface in the product, so it is on-demand only,
never continuous, level 2 (it asks), and it writes to a file you can find rather than
silently shipping pixels anywhere. Reading window *titles* is separated out as level 0,
because knowing which app is in front is far less invasive than photographing it.
"""

from __future__ import annotations

import asyncio
import ctypes
import logging
import os
import shutil
import sys
import time
import webbrowser
from ctypes import wintypes
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus, urlparse

from helios.config import data_dir
from helios.skills.registry import SkillError, skill

log = logging.getLogger(__name__)

SHOTS = data_dir() / "screenshots"
MAX_TITLE = 160


def _require_windows() -> None:
    if sys.platform != "win32":
        raise SkillError("this skill is only available on Windows")


# ---- windows ---------------------------------------------------------------


def _enumerate_windows() -> list[dict[str, Any]]:
    _require_windows()
    user32 = ctypes.windll.user32

    windows: list[dict[str, Any]] = []
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def visit(hwnd: int, _: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length == 0:
            return True  # untitled windows are almost always chrome, not content
        buffer = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buffer, length + 1)

        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))

        process = ""
        try:
            import psutil

            process = psutil.Process(pid.value).name()
        except Exception:
            process = ""

        windows.append(
            {
                "handle": int(hwnd),
                "title": buffer.value[:MAX_TITLE],
                "pid": pid.value,
                "process": process,
                "foreground": hwnd == user32.GetForegroundWindow(),
            }
        )
        return True

    user32.EnumWindows(callback_type(visit), 0)
    return windows


@skill(
    name="list_windows",
    capability="screen.read",
    description=(
        "List the titles of open windows and which one is in front. Reads titles only "
        "— it does not look at window contents."
    ),
    parameters={},
    summarise=lambda _: "Read open window titles",
)
async def list_windows() -> dict[str, Any]:
    windows = await asyncio.to_thread(_enumerate_windows)
    foreground = next((w for w in windows if w["foreground"]), None)
    return {
        "count": len(windows),
        "foreground": foreground,
        "windows": windows,
    }


@skill(
    name="capture_screen",
    capability="screen.capture",
    description=(
        "Take a screenshot and save it to the Helios screenshots folder. Use only when "
        "you actually need to see the screen; reading window titles is usually enough."
    ),
    parameters={},
    summarise=lambda _: "Capture the screen to an image file",
)
async def capture_screen() -> dict[str, Any]:
    _require_windows()
    if not shutil.which("powershell"):
        raise SkillError("PowerShell is needed to capture the screen")

    SHOTS.mkdir(parents=True, exist_ok=True)
    target = SHOTS / f"screen-{int(time.time())}.png"

    script = (
        "Add-Type -AssemblyName System.Windows.Forms,System.Drawing; "
        "$b = [System.Windows.Forms.SystemInformation]::VirtualScreen; "
        "$bmp = New-Object System.Drawing.Bitmap($b.Width, $b.Height); "
        "$g = [System.Drawing.Graphics]::FromImage($bmp); "
        "$g.CopyFromScreen($b.Left, $b.Top, 0, 0, $bmp.Size); "
        f"$bmp.Save('{target}'); "
        "$g.Dispose(); $bmp.Dispose(); "
        "Write-Output \"$($b.Width)x$($b.Height)\""
    )

    process = await asyncio.create_subprocess_exec(
        "powershell", "-NoProfile", "-NonInteractive", "-Command", script,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        stdin=asyncio.subprocess.DEVNULL,
    )
    stdout, stderr = await process.communicate()
    if process.returncode != 0 or not target.exists():
        raise SkillError(
            f"screen capture failed: {stderr.decode('utf-8', errors='replace')[:200]}"
        )

    return {
        "path": str(target),
        "resolution": stdout.decode("utf-8", errors="replace").strip(),
        "bytes": target.stat().st_size,
    }


# ---- browser ---------------------------------------------------------------


# Executable names for the browsers people actually name out loud.
BROWSERS: dict[str, tuple[str, ...]] = {
    "brave": ("brave.exe",),
    "chrome": ("chrome.exe",),
    "google chrome": ("chrome.exe",),
    "edge": ("msedge.exe",),
    "microsoft edge": ("msedge.exe",),
    "firefox": ("firefox.exe",),
    "opera": ("opera.exe", "launcher.exe"),
    "vivaldi": ("vivaldi.exe",),
}

BROWSER_DIRS = (
    r"%ProgramFiles%\BraveSoftware\Brave-Browser\Application",
    r"%ProgramFiles(x86)%\BraveSoftware\Brave-Browser\Application",
    r"%LOCALAPPDATA%\BraveSoftware\Brave-Browser\Application",
    r"%ProgramFiles%\Google\Chrome\Application",
    r"%ProgramFiles(x86)%\Google\Chrome\Application",
    r"%ProgramFiles(x86)%\Microsoft\Edge\Application",
    r"%ProgramFiles%\Mozilla Firefox",
    r"%ProgramFiles(x86)%\Mozilla Firefox",
)


def _find_browser(name: str) -> str | None:
    """Locate a browser executable by the name a person would say."""
    candidates = BROWSERS.get(name.strip().lower())
    if not candidates:
        # Allow a bare executable name or a full path too.
        candidates = (name if name.lower().endswith(".exe") else f"{name}.exe",)

    for candidate in candidates:
        found = shutil.which(candidate)
        if found:
            return found
        for directory in BROWSER_DIRS:
            path = Path(os.path.expandvars(directory)) / candidate
            if path.exists():
                return str(path)
    return None


async def _open(address: str, browser: str | None) -> dict[str, Any]:
    if browser:
        executable = _find_browser(browser)
        if executable is None:
            raise SkillError(
                f"could not find {browser} on this machine — it may not be installed"
            )
        process = await asyncio.create_subprocess_exec(
            executable, address,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        return {"opened": address, "browser": Path(executable).stem, "pid": process.pid}

    await asyncio.to_thread(webbrowser.open, address)
    return {"opened": address, "browser": "default"}


def _web_address(url: str) -> str:
    address = url.strip()
    if not address:
        raise SkillError("no address given")
    if "://" not in address:
        address = f"https://{address}"

    parsed = urlparse(address)
    if parsed.scheme not in ("http", "https"):
        # file:// and custom schemes can launch arbitrary handlers; that is a different
        # kind of action and should not ride in on "open a web page".
        raise SkillError(f"refusing to open a '{parsed.scheme}' address — web pages only")
    if not parsed.netloc:
        raise SkillError(f"'{url}' is not a usable web address")
    return address


@skill(
    name="open_url",
    capability="browser.navigate",
    description=(
        "Open a web address. Pass `browser` to use a specific one ('brave', 'chrome', "
        "'firefox', 'edge') — do that whenever the user named a browser earlier in the "
        "conversation, rather than falling back to the system default."
    ),
    parameters={
        "url": {"type": "string", "description": "The address to open"},
        "browser": {
            "type": "string",
            "description": "Browser to open it in, e.g. 'brave'. Omit for the default.",
        },
    },
    required=("url",),
    summarise=lambda a: (
        f"Open {a.get('url')} in {a['browser']}"
        if a.get("browser")
        else f"Open {a.get('url')} in the browser"
    ),
)
async def open_url(url: str, browser: str | None = None) -> dict[str, Any]:
    address = _web_address(url)
    result = await _open(address, browser)
    return {**result, "host": urlparse(address).netloc}


@skill(
    name="web_search",
    capability="browser.navigate",
    description=(
        "Search the web and open the results. Pass `browser` to use a specific one, "
        "and `site` to search within a site — `site='youtube'` searches YouTube "
        "directly rather than going through a search engine."
    ),
    parameters={
        "query": {"type": "string", "description": "What to search for"},
        "browser": {"type": "string", "description": "Browser to use, e.g. 'brave'"},
        "site": {
            "type": "string",
            "description": "Search inside a site: 'youtube', 'google', 'duckduckgo'",
        },
    },
    required=("query",),
    summarise=lambda a: (
        f"Search {a.get('site', 'the web')} for '{a.get('query')}'"
        + (f" in {a['browser']}" if a.get("browser") else "")
    ),
)
async def web_search(
    query: str, browser: str | None = None, site: str | None = None
) -> dict[str, Any]:
    text = query.strip()
    if not text:
        raise SkillError("nothing to search for")

    encoded = quote_plus(text)
    target = (site or "").strip().lower()
    address = {
        "youtube": f"https://www.youtube.com/results?search_query={encoded}",
        "google": f"https://www.google.com/search?q={encoded}",
        "duckduckgo": f"https://duckduckgo.com/?q={encoded}",
        "": f"https://duckduckgo.com/?q={encoded}",
    }.get(target)

    if address is None:
        # An unknown site still works — search the engine, scoped to that domain.
        address = f"https://duckduckgo.com/?q={quote_plus(f'site:{target} {text}')}"

    result = await _open(address, browser)
    return {"searched": text, "site": target or "duckduckgo", **result}


# ---- app links -------------------------------------------------------------

# Schemes an application registers to be driven from outside. Deliberately an
# allowlist: a custom scheme launches whatever handler is registered for it, which is a
# very different thing from opening a web page and must not ride in on `open_url`.
APP_SCHEMES: dict[str, str] = {
    "spotify": "Spotify",
    "vscode": "Visual Studio Code",
    "ms-settings": "Windows Settings",
    "steam": "Steam",
    "obsidian": "Obsidian",
    "slack": "Slack",
    "discord": "Discord",
    "zoommtg": "Zoom",
}

# The useful entry points, so the model does not have to guess a URI format.
APP_ACTIONS: dict[str, dict[str, str]] = {
    "spotify": {
        "search": "spotify:search:{q}",
        "open": "spotify:",
    },
    "vscode": {"open": "vscode://file/{q}"},
    "ms-settings": {"open": "ms-settings:{q}"},
    "obsidian": {"search": "obsidian://search?query={q}"},
}


@skill(
    name="open_in_app",
    capability="app.launch",
    description=(
        "Drive a desktop app through its own link scheme — the reliable way to search "
        "inside an app rather than clicking through its interface. "
        "`app='spotify', action='search', query='bairan'` opens that search in Spotify. "
        "Use `control_media` afterwards to actually play."
    ),
    parameters={
        "app": {
            "type": "string",
            "enum": sorted(APP_SCHEMES),
            "description": "Which application",
        },
        "action": {"type": "string", "description": "'search' or 'open'"},
        "query": {"type": "string", "description": "What to search for, if searching"},
    },
    required=("app",),
    summarise=lambda a: (
        f"Search {a.get('app')} for '{a.get('query')}'"
        if a.get("query")
        else f"Open {a.get('app')}"
    ),
)
async def open_in_app(app: str, action: str = "open", query: str = "") -> dict[str, Any]:
    key = app.strip().lower()
    if key not in APP_SCHEMES:
        raise SkillError(
            f"'{app}' is not one I can drive by link — try {', '.join(sorted(APP_SCHEMES))}"
        )

    templates = APP_ACTIONS.get(key, {})
    template = templates.get(action.strip().lower())
    if template is None:
        if query:
            raise SkillError(f"{APP_SCHEMES[key]} has no '{action}' link — try 'open'")
        template = f"{key}:"

    uri = template.replace("{q}", quote_plus(query.strip()) if query else "")

    if sys.platform != "win32":
        raise SkillError("app links are only wired up on Windows")

    try:
        await asyncio.to_thread(os.startfile, uri)  # type: ignore[attr-defined]
    except OSError as exc:
        raise SkillError(
            f"could not open {APP_SCHEMES[key]} — it may not be installed: {exc}"
        ) from exc

    return {"app": APP_SCHEMES[key], "action": action, "query": query, "uri": uri}


# ---- notifications ---------------------------------------------------------


@skill(
    name="notify",
    capability="device.notify",
    description="Show a desktop notification on this machine.",
    parameters={
        "title": {"type": "string", "description": "Notification title"},
        "message": {"type": "string", "description": "Notification body"},
    },
    required=("title", "message"),
    summarise=lambda a: f"Notify: {a.get('title')}",
)
async def notify(title: str, message: str) -> dict[str, Any]:
    _require_windows()

    # Toast XML via WinRT would be nicer, but it needs a registered AppUserModelID.
    # A balloon tip works on every Windows install with nothing to set up.
    script = (
        "Add-Type -AssemblyName System.Windows.Forms; "
        "$n = New-Object System.Windows.Forms.NotifyIcon; "
        "$n.Icon = [System.Drawing.SystemIcons]::Information; "
        "$n.Visible = $true; "
        f"$n.BalloonTipTitle = [Console]::In.ReadLine(); "
        f"$n.BalloonTipText = [Console]::In.ReadToEnd(); "
        "$n.ShowBalloonTip(6000); "
        "Start-Sleep -Seconds 6; "
        "$n.Dispose()"
    )
    process = await asyncio.create_subprocess_exec(
        "powershell", "-NoProfile", "-NonInteractive", "-Command", script,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )
    payload = f"{title.replace(chr(10), ' ')}\n{message}".encode()
    # Do not wait out the six-second display; the notification is fire and forget.
    asyncio.create_task(_drain(process, payload))
    return {"notified": title}


async def _drain(process: asyncio.subprocess.Process, payload: bytes) -> None:
    try:
        await process.communicate(payload)
    except Exception:
        log.debug("notification process ended unexpectedly")


def _unused() -> Path:
    return SHOTS
