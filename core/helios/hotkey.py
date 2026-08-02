"""System-wide hotkeys.

`RegisterHotKey` claims the combination at the OS level, so it fires whatever has
focus — a game, a full-screen video, nothing at all. That is the whole point: a voice
assistant you can only reach by first finding its window is not one you will use.

Windows delivers hotkeys as `WM_HOTKEY` messages to a thread's message queue, and that
thread must sit in a `GetMessage` loop. So this owns a dedicated thread and hands
presses back to the event loop with `call_soon_threadsafe`.

Registration can fail — another application may already own the combination. That is
reported rather than swallowed, because a hotkey that silently does nothing is worse
than one you know you need to change.
"""

from __future__ import annotations

import asyncio
import ctypes
import logging
import sys
import threading
from collections.abc import Awaitable, Callable
from ctypes import wintypes

log = logging.getLogger(__name__)

MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN = 0x0001, 0x0002, 0x0004, 0x0008
MOD_NOREPEAT = 0x4000
WM_HOTKEY, WM_QUIT = 0x0312, 0x0012

MODIFIERS = {
    "alt": MOD_ALT,
    "ctrl": MOD_CONTROL,
    "control": MOD_CONTROL,
    "shift": MOD_SHIFT,
    "win": MOD_WIN,
    "super": MOD_WIN,
}

KEYS: dict[str, int] = {
    "space": 0x20, "enter": 0x0D, "tab": 0x09, "escape": 0x1B,
    "insert": 0x2D, "delete": 0x2E, "home": 0x24, "end": 0x23,
    "pageup": 0x21, "pagedown": 0x22, "backspace": 0x08,
    **{f"f{i}": 0x6F + i for i in range(1, 13)},
    **{c: ord(c.upper()) for c in "abcdefghijklmnopqrstuvwxyz0123456789"},
}


class HotkeyError(Exception):
    pass


def parse(combination: str) -> tuple[int, int]:
    """'ctrl+shift+space' -> (modifier mask, virtual key code)."""
    parts = [p.strip().lower() for p in combination.split("+") if p.strip()]
    if not parts:
        raise HotkeyError("no hotkey given")

    mods = 0
    key: int | None = None
    for part in parts:
        if part in MODIFIERS:
            mods |= MODIFIERS[part]
        elif part in KEYS:
            if key is not None:
                raise HotkeyError(f"'{combination}' names more than one key")
            key = KEYS[part]
        else:
            raise HotkeyError(f"'{part}' is not a key I recognise")

    if key is None:
        raise HotkeyError(f"'{combination}' is only modifiers — it needs a key too")
    if not mods:
        # Claiming a bare key globally would break normal typing everywhere.
        raise HotkeyError(f"'{combination}' needs a modifier, e.g. ctrl+shift+space")
    return mods, key


class HotkeyListener:
    """Owns a thread with a Windows message loop, one registration per combination."""

    def __init__(self) -> None:
        self._thread: threading.Thread | None = None
        self._thread_id: int | None = None
        self._bindings: dict[int, tuple[str, Callable[[], Awaitable[None]]]] = {}
        self._pending: list[tuple[int, int, int, str, Callable[[], Awaitable[None]]]] = []
        self._loop: asyncio.AbstractEventLoop | None = None
        self._ready = threading.Event()
        self._error: str | None = None
        self._running = False

    @property
    def running(self) -> bool:
        return self._running

    @property
    def registered(self) -> list[str]:
        return [name for name, _ in self._bindings.values()]

    def bind(self, combination: str, handler: Callable[[], Awaitable[None]]) -> None:
        """Queue a binding. Takes effect when `start` runs."""
        mods, key = parse(combination)
        self._pending.append((len(self._pending) + 1, mods | MOD_NOREPEAT, key, combination, handler))

    async def start(self) -> None:
        if sys.platform != "win32":
            raise HotkeyError("global hotkeys are only implemented on Windows")
        if self._running:
            return
        if not self._pending:
            return

        self._loop = asyncio.get_running_loop()
        self._ready.clear()
        self._error = None
        self._thread = threading.Thread(target=self._run, name="hotkeys", daemon=True)
        self._thread.start()

        # Registration happens on that thread; wait for it to report back.
        await asyncio.to_thread(self._ready.wait, 5.0)
        if self._error:
            raise HotkeyError(self._error)
        self._running = True
        log.info("global hotkeys active: %s", ", ".join(self.registered))

    def reset(self) -> None:
        """Drop queued bindings after a failed start, so a retry is not additive."""
        self.stop()
        self._pending.clear()
        self._bindings.clear()
        self._ready.clear()
        self._error = None

    def stop(self) -> None:
        if self._thread_id is not None:
            ctypes.windll.user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
        self._running = False
        self._thread = None
        self._thread_id = None

    def _run(self) -> None:
        user32 = ctypes.windll.user32
        self._thread_id = ctypes.windll.kernel32.GetCurrentThreadId()

        failed: list[str] = []
        for ident, mods, key, name, handler in self._pending:
            if user32.RegisterHotKey(None, ident, mods, key):
                self._bindings[ident] = (name, handler)
            else:
                # Almost always means another application already owns it.
                failed.append(name)

        if failed and not self._bindings:
            self._error = (
                f"could not register {', '.join(failed)} — another application "
                f"is already using it. Choose a different combination in Settings."
            )
            self._ready.set()
            return
        if failed:
            log.warning("could not register %s; the rest are active", ", ".join(failed))

        self._ready.set()

        message = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
            if message.message == WM_HOTKEY:
                binding = self._bindings.get(message.wParam)
                if binding and self._loop is not None:
                    _, handler = binding
                    # Hop back to the event loop; everything downstream is async.
                    asyncio.run_coroutine_threadsafe(handler(), self._loop)

        for ident in self._bindings:
            user32.UnregisterHotKey(None, ident)
        self._bindings.clear()


listener = HotkeyListener()
