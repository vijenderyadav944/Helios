"""The floating listening indicator.

A small always-on-top orb in the corner of the screen that lights up while the
microphone is open, the way an assistant should: you press the hotkey while looking at
something else, and something visible confirms it heard you.

Runs as its own process. Tkinter insists on owning the main thread, and an overlay that
could wedge the orchestrator's event loop would be a bad trade for a status light — so
it is just another client of the daemon's WebSocket, watching the same `voice.*` events
the HUD does. If it crashes, Helios does not notice.

Tkinter is used because it is in the standard library. This is a coloured circle; it
does not warrant a GUI dependency.
"""

from __future__ import annotations

import json
import logging
import math
import queue
import threading
from dataclasses import dataclass
from typing import Any

log = logging.getLogger(__name__)

SIZE = 212
MARGIN = 26
# The dial sits above centre so the wordmark has its own band underneath rather than
# being drawn over the segment ring.
DIAL_Y = 88
# Chroma-keyed away, so the window reads as a floating instrument rather than a box.
TRANSPARENT = "#010203"

STATES: dict[str, tuple[str, str]] = {
    # state -> (colour, caption)
    "idle": ("#8a5a1a", "STANDBY"),
    "listening": ("#ff4d1c", "LISTENING"),
    "thinking": ("#7b4bff", "PROCESSING"),
    "working": ("#ffb000", "WORKING"),
    "speaking": ("#ffb000", "SPEAKING"),
}

# The dial's fixed furniture. Rings are (radius fraction, gap pattern) — broken arcs
# rather than closed circles, which is what makes an instrument read as an instrument.
OUTER_ARCS = ((0, 78), (96, 62), (188, 54), (256, 68))
TICK_COUNT = 60
SEGMENT_COUNT = 30

# Radii, leaving room under the dial for the wordmark.
R_OUTER = 74
R_TICK = 62
R_SEG = 48
R_INNER = 32
R_CORE = 15

# How long a transient state lingers before falling back to hidden.
LINGER_MS = 2600


@dataclass
class Overlay:
    corner: str = "bottom-right"
    demo: bool = False

    def run(self) -> None:
        import tkinter as tk

        _become_dpi_aware()
        events: queue.Queue[tuple[str, str]] = queue.Queue()
        if self.demo:
            # Cycle the states so the indicator can be seen without saying anything.
            threading.Thread(target=_demo, args=(events,), daemon=True, name="overlay-demo").start()
        else:
            threading.Thread(target=_listen, args=(events,), daemon=True, name="overlay-ws").start()

        root = tk.Tk()
        root.overrideredirect(True)  # no title bar, no border
        root.attributes("-topmost", True)
        root.attributes("-transparentcolor", TRANSPARENT)
        root.configure(bg=TRANSPARENT)

        screen_w = root.winfo_screenwidth()
        screen_h = root.winfo_screenheight()
        x = screen_w - SIZE - MARGIN if "right" in self.corner else MARGIN
        y = screen_h - SIZE - MARGIN - 40 if "bottom" in self.corner else MARGIN
        root.geometry(f"{SIZE}x{SIZE}+{x}+{y}")

        canvas = tk.Canvas(root, width=SIZE, height=SIZE, bg=TRANSPARENT, highlightthickness=0)
        canvas.pack()

        centre = SIZE / 2
        middle = DIAL_Y
        state = {"name": "idle", "phase": 0.0, "hide_at": 0}

        def ring(radius: float, colour: str, width: int, start: float, extent: float) -> None:
            canvas.create_arc(
                centre - radius, middle - radius, centre + radius, middle + radius,
                start=start, extent=extent, style="arc", outline=colour, width=width,
            )

        def spoke(angle: float, inner: float, outer: float, colour: str, width: int) -> None:
            rad = math.radians(angle)
            canvas.create_line(
                centre + math.cos(rad) * inner, middle - math.sin(rad) * inner,
                centre + math.cos(rad) * outer, middle - math.sin(rad) * outer,
                fill=colour, width=width,
            )

        def paint() -> None:
            canvas.delete("all")
            name = state["name"]
            colour, caption = STATES.get(name, STATES["idle"])

            if name == "idle" and not self.demo:
                root.withdraw()
                return
            root.deiconify()

            state["phase"] += 0.05
            phase = state["phase"]
            pulse = math.sin(phase * 2.4) * 0.5 + 0.5
            # Breathing while it is waiting on you, steady while it is busy.
            beat = pulse if name in ("listening", "thinking") else 0.6

            dim = _blend(colour, TRANSPARENT, 0.34)
            faint = _blend(colour, TRANSPARENT, 0.18)
            bright = _blend(colour, "#ffffff", 0.72)

            # Outer broken ring, turning slowly. Gaps are what stop it reading as a plate.
            spin = math.degrees(phase) * 0.5
            for offset, extent in OUTER_ARCS:
                ring(R_OUTER, dim, 2, spin + offset, extent)
            ring(R_OUTER - 7, faint, 1, -spin * 0.7, 360)

            # Graduated tick marks, every fifth one long — a scale, not decoration.
            for index in range(TICK_COUNT):
                angle = index * (360 / TICK_COUNT) - spin * 0.25
                long = index % 5 == 0
                spoke(
                    angle,
                    R_TICK - (9 if long else 4),
                    R_TICK,
                    dim if long else faint,
                    2 if long else 1,
                )

            # Segment blocks, counter-rotating. The lit fraction tracks the pulse, so the
            # dial is reporting something rather than just spinning.
            lit = int(SEGMENT_COUNT * (0.35 + 0.45 * beat))
            for index in range(SEGMENT_COUNT):
                angle = index * (360 / SEGMENT_COUNT) + spin * 0.9
                on = index < lit
                spoke(angle, R_SEG - 8, R_SEG, colour if on else faint, 3 if on else 2)

            # Inner bezel and reticle.
            ring(R_INNER, dim, 1, 0, 360)
            for angle in (45, 135, 225, 315):
                spoke(angle, R_INNER - 5, R_INNER + 5, dim, 1)

            # Core, breathing.
            core = R_CORE * (0.82 + 0.18 * beat)
            canvas.create_oval(
                centre - core, middle - core, centre + core, middle + core,
                fill=_blend(colour, TRANSPARENT, 0.55), outline=colour, width=2,
            )
            pip = core * 0.36
            canvas.create_oval(
                centre - pip, middle - pip, centre + pip, middle + pip,
                fill=bright, outline="",
            )

            # Wordmark in its own band below the dial, with a rule either side of it —
            # the plate the reference hangs its status text on.
            label_y = middle + R_OUTER + 16
            canvas.create_text(
                centre, label_y, text="H E L I O S",
                fill=bright, font=("Consolas", 10, "bold"),
            )
            for direction in (-1, 1):
                canvas.create_line(
                    centre + direction * 44, label_y, centre + direction * 74, label_y,
                    fill=dim, width=1,
                )
            canvas.create_text(
                centre, label_y + 15, text=caption,
                fill=_blend(colour, "#ffffff", 0.5), font=("Consolas", 7, "bold"),
            )

        def tick() -> None:
            now = root.tk.call("clock", "milliseconds")
            while True:
                try:
                    kind, value = events.get_nowait()
                except queue.Empty:
                    break
                if kind == "state":
                    state["name"] = value
                    state["hide_at"] = now + LINGER_MS if value != "listening" else 0

            # Listening persists until told otherwise; everything else fades out.
            if (
                not self.demo
                and state["hide_at"]
                and now > state["hide_at"]
                and state["name"] != "listening"
            ):
                state["name"] = "idle"

            paint()
            root.after(60, tick)

        root.withdraw()
        tick()
        root.mainloop()


def _become_dpi_aware() -> None:
    """Report real pixels, not scaled ones.

    Tkinter is not DPI-aware, so on a display at 125% it believes a 1920x1080 screen is
    1536x864. The orb then gets placed at 1376,664 — comfortably inside the desktop
    instead of tucked into the corner where it belongs.
    """
    import sys

    if sys.platform != "win32":
        return
    import ctypes

    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # per-monitor aware
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            log.debug("could not set DPI awareness; the orb may sit off the corner")


def _blend(colour: str, toward: str, amount: float) -> str:
    a = tuple(int(colour[i : i + 2], 16) for i in (1, 3, 5))
    b = tuple(int(toward[i : i + 2], 16) for i in (1, 3, 5))
    mixed = tuple(round(x + (y - x) * (1 - amount)) for x, y in zip(a, b, strict=True))
    return "#{:02x}{:02x}{:02x}".format(*mixed)


# Which bus topics mean which visible state.
TOPIC_STATE: dict[str, str] = {
    "voice.capture.started": "listening",
    "voice.wake": "listening",
    # Woken, but nothing was said after the wake word. Staying on "listening" is the
    # honest signal: Helios is up and waiting, rather than having quietly given up.
    "voice.awaiting": "listening",
    "voice.capture.stopped": "thinking",
    "voice.transcript": "thinking",
    "model.routed": "thinking",
    "agent.working": "working",
    "plan.step": "working",
    "voice.speaking": "speaking",
    "conversation.turn": "idle",
    "voice.empty": "idle",
    "voice.error": "idle",
}


# Reconnect delays. A daemon restart should be picked up quickly; a wrong token or a
# daemon that is simply not running should not be retried at two attempts a second
# forever — that is what filled the log with thousands of 403s.
BACKOFF = (1.0, 2.0, 4.0, 8.0, 15.0, 30.0)


def _listen(events: queue.Queue[tuple[str, str]]) -> None:
    """Follow the daemon's event stream, reconnecting for as long as we are running."""
    import time

    try:
        from websockets.sync.client import connect
    except ImportError:
        log.error("the overlay needs the websockets package")
        return

    failures = 0
    complained = False

    while True:
        # Re-read the token every attempt. The daemon writes a new one if the file has
        # gone missing, and an overlay holding the old value would otherwise be locked
        # out until someone restarted it by hand.
        try:
            from helios.api.server import load_token
            from helios.config import Settings

            settings = Settings.load()
            url = (
                f"ws://{settings.server.host}:{settings.server.port}"
                f"/ws?token={load_token()}"
            )
        except Exception:
            log.exception("could not work out where the daemon is")
            time.sleep(BACKOFF[-1])
            continue

        try:
            with connect(url, open_timeout=5) as socket:
                failures = 0
                complained = False
                for raw in socket:
                    try:
                        event = json.loads(raw)
                    except (TypeError, ValueError):
                        continue
                    state = _state_for(event)
                    if state:
                        events.put(("state", state))
        except Exception as exc:
            rejected = "403" in str(exc) or "401" in str(exc)
            if rejected and not complained:
                # Retrying a rejected token with the same token cannot work. Say so
                # once, then back off rather than hammering.
                log.warning(
                    "the daemon rejected this overlay's token — it is probably from an "
                    "earlier run. Restart the overlay, or leave it: it re-reads the "
                    "token on every attempt and will reconnect once they agree."
                )
                complained = True

            delay = BACKOFF[min(failures, len(BACKOFF) - 1)]
            failures += 1
            time.sleep(delay)


def _state_for(event: dict[str, Any]) -> str | None:
    topic = event.get("topic", "")
    if topic in TOPIC_STATE:
        # An assistant turn ends the exchange; a user turn is just the echo of what
        # was heard and should not clear the indicator.
        if topic == "conversation.turn" and event.get("payload", {}).get("role") != "assistant":
            return None
        return TOPIC_STATE[topic]
    return None


def _demo(events: queue.Queue[tuple[str, str]]) -> None:
    import time

    while True:
        for state in ("listening", "thinking", "working", "speaking"):
            events.put(("state", state))
            time.sleep(2.6)


def main(corner: str = "bottom-right", demo: bool = False) -> None:
    logging.basicConfig(level=logging.INFO)
    Overlay(corner=corner, demo=demo).run()


if __name__ == "__main__":
    import sys

    main(demo="--demo" in sys.argv)
