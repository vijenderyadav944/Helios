"""Everyday tasks that are a keystroke, if you know the keystroke.

This exists because a model asked to "duplicate this tab" reached for `ctrl+shift+t`
— which reopens a *closed* tab — and then explained why it had not worked instead of
trying something else. The knowledge was the missing part, not the capability.

Kept as **data, not prompt text**. A table can be extended with one line, is testable,
and does not consume context on every turn. Prompt instructions for fifty shortcuts
would be neither.

Some tasks are a *sequence* rather than a chord. Duplicating a tab in any Chromium
browser is "focus the address bar, then open what is in it in a new tab" — two presses,
in order, which is why a recipe is a list.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any

from helios.skills.registry import SkillError, skill


@dataclass(frozen=True, slots=True)
class Recipe:
    task: str
    keys: tuple[str, ...]
    note: str = ""
    # Which app this applies to. "" means anywhere.
    app: str = ""
    aliases: tuple[str, ...] = field(default_factory=tuple)

    def matches(self, wanted: str) -> bool:
        wanted = wanted.strip().lower()
        return wanted == self.task or wanted in self.aliases


# Ordered so the first match wins: app-specific recipes come before the generic ones.
RECIPES: tuple[Recipe, ...] = (
    # ---- browser tabs and windows -------------------------------------------
    Recipe("duplicate tab", ("alt+d", "alt+enter"), app="browser",
           note="focus the address bar, then open that URL in a new tab",
           aliases=("duplicate this tab", "copy tab", "clone tab", "same tab again")),
    Recipe("new tab", ("ctrl+t",), app="browser", aliases=("open a new tab",)),
    Recipe("close tab", ("ctrl+w",), app="browser", aliases=("close this tab",)),
    Recipe("reopen closed tab", ("ctrl+shift+t",), app="browser",
           aliases=("undo close tab", "restore tab", "get that tab back")),
    Recipe("next tab", ("ctrl+tab",), app="browser", aliases=("switch tab",)),
    Recipe("previous tab", ("ctrl+shift+tab",), app="browser"),
    Recipe("address bar", ("alt+d",), app="browser",
           aliases=("focus the url bar", "go to the address bar")),
    Recipe("reload", ("f5",), app="browser", aliases=("refresh", "refresh the page")),
    Recipe("hard reload", ("ctrl+shift+r",), app="browser",
           note="bypasses the cache", aliases=("force refresh", "reload ignoring cache")),
    Recipe("find on page", ("ctrl+f",), app="browser", aliases=("search this page",)),
    Recipe("bookmark", ("ctrl+d",), app="browser", aliases=("save this page",)),
    Recipe("history", ("ctrl+h",), app="browser"),
    Recipe("downloads", ("ctrl+j",), app="browser"),
    Recipe("private window", ("ctrl+shift+n",), app="browser",
           aliases=("incognito", "private browsing")),
    Recipe("developer tools", ("f12",), app="browser", aliases=("devtools", "inspect")),
    Recipe("zoom in", ("ctrl+plus",), app="browser"),
    Recipe("zoom out", ("ctrl+minus",), app="browser"),
    Recipe("reset zoom", ("ctrl+0",), app="browser"),
    Recipe("browser full screen", ("f11",), app="browser",
           note="the whole browser window, not the video",
           aliases=("fullscreen the browser", "full screen window")),

    # ---- video players ------------------------------------------------------
    # `f` and `f11` are different things and the difference matters: one makes the video
    # full screen, the other makes the browser chrome disappear.
    Recipe("full screen video", ("f",), app="video",
           note="the video itself — this is the plain F key, not F11",
           aliases=("fullscreen", "full screen", "make it full screen", "f key",
                    "the f key", "make the video full screen")),
    Recipe("theater mode", ("t",), app="video", aliases=("cinema mode", "wide mode")),
    Recipe("play pause", ("k",), app="video",
           aliases=("pause", "resume", "play", "pause the video")),
    Recipe("mute", ("m",), app="video", aliases=("unmute", "silence")),
    Recipe("skip forward", ("l",), app="video", note="ten seconds", aliases=("forward",)),
    Recipe("skip back", ("j",), app="video", note="ten seconds", aliases=("rewind", "back")),
    Recipe("next video", ("shift+n",), app="video"),
    Recipe("captions", ("c",), app="video", aliases=("subtitles", "cc")),
    Recipe("miniplayer", ("i",), app="video"),

    # ---- windows ------------------------------------------------------------
    Recipe("minimise window", ("win+down",), aliases=("minimize", "minimise", "hide window")),
    Recipe("maximise window", ("win+up",), aliases=("maximize", "maximise")),
    Recipe("snap left", ("win+left",), aliases=("dock left", "half screen left")),
    Recipe("snap right", ("win+right",), aliases=("dock right", "half screen right")),
    Recipe("close window", ("alt+f4",), aliases=("quit this app",)),
    Recipe("switch app", ("alt+tab",), aliases=("next window", "change window")),
    Recipe("show desktop", ("win+d",), aliases=("minimise everything",)),
    Recipe("task view", ("win+tab",), aliases=("all windows", "window overview")),
    Recipe("new desktop", ("ctrl+win+d",), aliases=("new virtual desktop",)),

    # ---- system -------------------------------------------------------------
    Recipe("lock", ("win+l",), aliases=("lock the screen", "lock my pc")),
    Recipe("screenshot", ("win+shift+s",), note="opens the snipping overlay",
           aliases=("snip", "capture the screen", "grab a screenshot")),
    Recipe("clipboard history", ("win+v",)),
    Recipe("emoji", ("win+period",), aliases=("emoji picker",)),
    Recipe("file explorer", ("win+e",), aliases=("open explorer", "open files")),
    Recipe("settings", ("win+i",), aliases=("windows settings",)),
    Recipe("run dialog", ("win+r",), aliases=("run box",)),
    Recipe("task manager", ("ctrl+shift+escape",)),

    # ---- text ---------------------------------------------------------------
    Recipe("copy", ("ctrl+c",)),
    Recipe("cut", ("ctrl+x",)),
    Recipe("paste", ("ctrl+v",)),
    Recipe("paste as plain text", ("ctrl+shift+v",), aliases=("paste without formatting",)),
    Recipe("undo", ("ctrl+z",)),
    Recipe("redo", ("ctrl+y",)),
    Recipe("select all", ("ctrl+a",)),
    Recipe("save", ("ctrl+s",)),
    Recipe("print", ("ctrl+p",)),
)


def find(task: str, app: str = "") -> Recipe | None:
    """The recipe for this task, preferring one that matches the app in question."""
    wanted = (task or "").strip().lower()
    if not wanted:
        return None

    hits = [recipe for recipe in RECIPES if recipe.matches(wanted)]
    if not hits:
        # A looser pass, so "make it fullscreen please" still lands.
        hits = [
            recipe for recipe in RECIPES
            if recipe.task in wanted or any(alias in wanted for alias in recipe.aliases)
        ]
    if not hits:
        return None

    context = (app or "").strip().lower()
    if context:
        for recipe in hits:
            if recipe.app and recipe.app in context:
                return recipe
        for recipe in hits:
            if not recipe.app:
                return recipe
    return hits[0]


def suggestions(task: str, limit: int = 6) -> list[str]:
    """Near misses, so a failure names what *is* known rather than just saying no."""
    words = {w for w in (task or "").lower().split() if len(w) > 2}
    scored = [
        (len(words & set(recipe.task.split())), recipe.task)
        for recipe in RECIPES
    ]
    ranked = [name for score, name in sorted(scored, key=lambda p: -p[0]) if score]
    return ranked[:limit] or [recipe.task for recipe in RECIPES[:limit]]


@skill(
    name="do_shortcut",
    capability="input.navigate",
    description=(
        "Carry out a common desktop or browser task by its keyboard shortcut — "
        "duplicate a tab, make a video full screen, snap a window, take a screenshot, "
        "reopen a closed tab, and so on. Prefer this over guessing key combinations: "
        "it knows the real shortcut, including the ones that are two presses. Pass "
        "`app` (browser, video, explorer…) when the same words mean different things "
        "in different places."
    ),
    parameters={
        "task": {
            "type": "string",
            "description": "What to do, in plain words — e.g. 'duplicate tab', "
                           "'full screen video', 'snap left', 'screenshot'",
        },
        "app": {
            "type": "string",
            "description": "Where it applies: browser, video, explorer. Optional.",
        },
    },
    required=("task",),
    summarise=lambda a: f"{a.get('task')}"
    + (f" in {a['app']}" if a.get("app") else ""),
)
async def do_shortcut(task: str, app: str = "") -> dict[str, Any]:
    from helios.skills.input import press_keys

    recipe = find(task, app)
    if recipe is None:
        raise SkillError(
            f"I do not have a shortcut for '{task}'. I do know: "
            f"{', '.join(suggestions(task))}. If you tell me the keys, I can press them "
            f"with press_keys."
        )

    pressed: list[str] = []
    for combination in recipe.keys:
        await press_keys(keys=combination)
        pressed.append(combination)
        if len(recipe.keys) > 1:
            # A sequence needs the app to catch up between presses — the second key of
            # "duplicate tab" is meaningless until the address bar has actually focused.
            await asyncio.sleep(0.25)

    return {
        "task": recipe.task,
        "pressed": pressed,
        "note": recipe.note,
        # Returned so the reply can say what was done rather than what was asked for.
        "summary": f"Pressed {' then '.join(pressed)}"
        + (f" — {recipe.note}" if recipe.note else ""),
    }


@skill(
    name="list_shortcuts",
    capability="screen.read",
    description=(
        "List the everyday tasks Helios can do with a keyboard shortcut, optionally "
        "filtered to one app. Use when unsure whether a shortcut is known."
    ),
    parameters={"app": {"type": "string", "description": "browser, video, or blank for all"}},
    summarise=lambda a: "List known shortcuts" + (f" for {a['app']}" if a.get("app") else ""),
)
async def list_shortcuts(app: str = "") -> dict[str, Any]:
    context = (app or "").strip().lower()
    shown = [r for r in RECIPES if not context or (r.app and r.app in context)]
    return {
        "count": len(shown),
        "shortcuts": [
            {"task": r.task, "keys": " then ".join(r.keys), "where": r.app or "anywhere",
             "note": r.note}
            for r in shown
        ],
    }
