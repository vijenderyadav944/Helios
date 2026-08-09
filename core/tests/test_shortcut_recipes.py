"""Everyday tasks that are a keystroke, if you know the keystroke.

Asked to duplicate a tab, Helios pressed `ctrl+shift+t` — which reopens a *closed* tab
— then explained why that had not worked rather than trying something else. The
knowledge was missing, not the capability.

The `f` / `f11` pair is the sharpest case in here, and it is a real transcript: the user
asked five times for the plain F key while Helios insisted it had pressed F11.
"""

from __future__ import annotations

import pytest

from helios.skills.recipes import RECIPES, find, suggestions


# ---- the two that caused this ----------------------------------------------


def test_duplicating_a_tab_is_not_reopening_a_closed_one():
    recipe = find("duplicate tab", app="brave browser")

    assert recipe.keys == ("alt+d", "alt+enter")
    assert "ctrl+shift+t" not in recipe.keys, "that reopens a closed tab, a different thing"


def test_reopening_a_closed_tab_is_still_available_under_its_own_name():
    assert find("reopen closed tab", app="browser").keys == ("ctrl+shift+t",)
    assert find("get that tab back", app="browser").keys == ("ctrl+shift+t",)


@pytest.mark.parametrize(
    "phrasing",
    ["full screen video", "fullscreen", "make it full screen", "the f key", "f key"],
)
def test_the_plain_f_key_makes_a_video_full_screen(phrasing):
    """The exact request that was misheard as f11, five times running."""
    recipe = find(phrasing, app="video")

    assert recipe.keys == ("f",)
    assert "not F11" in recipe.note


def test_f11_is_still_reachable_when_the_browser_is_what_is_meant():
    recipe = find("browser full screen", app="browser")

    assert recipe.keys == ("f11",)
    assert "not the video" in recipe.note


def test_app_context_decides_between_two_readings_of_full_screen():
    """Same words, different meaning depending on where you are."""
    assert find("full screen", app="video").keys == ("f",)
    assert find("browser full screen", app="brave").keys == ("f11",)


# ---- lookup behaviour -------------------------------------------------------


@pytest.mark.parametrize(
    ("task", "keys"),
    [
        ("screenshot", ("win+shift+s",)),
        ("snap left", ("win+left",)),
        ("lock my pc", ("win+l",)),
        ("paste without formatting", ("ctrl+shift+v",)),
        ("clipboard history", ("win+v",)),
        ("hard reload", ("ctrl+shift+r",)),
        ("task manager", ("ctrl+shift+escape",)),
    ],
)
def test_everyday_tasks_resolve(task, keys):
    assert find(task).keys == keys


def test_a_sentence_still_finds_the_recipe():
    """People say "can you make it full screen please", not "full screen video"."""
    assert find("can you make it full screen please", app="video").keys == ("f",)


def test_an_unknown_task_returns_nothing_rather_than_a_wrong_guess():
    assert find("summon a dragon") is None
    assert find("") is None


def test_a_failure_names_what_is_actually_known():
    """"I cannot do that" is useless; "I know these" is a next step."""
    named = suggestions("close the tab")

    assert named
    assert any("tab" in name for name in named)


# ---- the table itself -------------------------------------------------------


def test_every_recipe_presses_keys_that_exist():
    """A recipe naming a key `press_keys` does not know would fail at use time."""
    from helios.skills.input import KEYS

    unknown = []
    for recipe in RECIPES:
        for combination in recipe.keys:
            for part in combination.split("+"):
                if part.strip().lower() not in KEYS:
                    unknown.append(f"{recipe.task}: {part}")
    assert not unknown, f"recipes referencing unknown keys: {unknown}"


def test_no_two_recipes_claim_the_same_name_in_the_same_place():
    seen: set[tuple[str, str]] = set()
    clashes = []
    for recipe in RECIPES:
        key = (recipe.task, recipe.app)
        if key in seen:
            clashes.append(recipe.task)
        seen.add(key)
    assert not clashes, f"duplicate recipes: {clashes}"


def test_multi_step_recipes_are_ordered_sequences():
    """"Duplicate tab" is meaningless if the two presses arrive in the wrong order."""
    recipe = find("duplicate tab", app="browser")

    assert len(recipe.keys) == 2
    assert recipe.keys[0] == "alt+d", "the address bar must be focused first"
