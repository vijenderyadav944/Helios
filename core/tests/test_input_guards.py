"""Guards on desktop input.

Clicking cannot be undone, and a click at coordinates a model invented can land on
anything. These cover the checks that stand between a hallucinated number and a real
button press.
"""

from __future__ import annotations

import sys

import pytest

from helios.permissions import ActionRequest, PermissionEngine
from helios.permissions.levels import CAPABILITIES, Level
from helios.skills import SkillError
from helios.skills import skill_registry as registry

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows input APIs")


async def test_click_off_screen_is_refused(monkeypatch):
    from helios.skills import input as input_skills

    monkeypatch.setattr(input_skills, "_prepare", lambda: (0, 0, 1920, 1080))

    with pytest.raises(SkillError, match="outside the desktop"):
        await input_skills.click(x=9999, y=9999)


async def test_click_inside_the_desktop_is_allowed_through_the_guard(monkeypatch):
    from helios.skills import input as input_skills

    sent: list[object] = []
    monkeypatch.setattr(input_skills, "_prepare", lambda: (0, 0, 1920, 1080))
    monkeypatch.setattr(input_skills, "_send", lambda *events: sent.extend(events))

    await input_skills.click(x=960, y=540)
    assert sent, "a click inside the desktop should reach SendInput"


async def test_unknown_key_names_are_rejected():
    from helios.skills import input as input_skills

    with pytest.raises(SkillError, match="not a key I know"):
        await input_skills.press_keys(keys="ctrl+flurb")


async def test_overlong_text_is_refused():
    from helios.skills import input as input_skills

    with pytest.raises(SkillError, match="write it to a file"):
        await input_skills.type_text(text="x" * 5000)


async def test_bad_mouse_button_is_rejected(monkeypatch):
    from helios.skills import input as input_skills

    monkeypatch.setattr(input_skills, "_prepare", lambda: (0, 0, 1920, 1080))
    with pytest.raises(SkillError, match="button must be one of"):
        await input_skills.click(x=10, y=10, button="pinky")


def test_input_is_irreversible_so_it_always_confirms():
    """There is no undo for a click, so policy must never be able to wave it through."""
    capability = CAPABILITIES["input.control"]
    assert capability.reversible is False
    assert capability.level is Level.MEDIUM


async def test_a_permissive_policy_still_prompts_for_input():
    from helios.config import PermissionConfig, Settings

    settings = Settings()
    settings.permissions = PermissionConfig(
        policy={str(i): "allow" for i in range(5)}, always_confirm=[]
    )
    engine = PermissionEngine(settings)

    decision, _ = await engine.evaluate(
        ActionRequest(capability="input.control", actor="test", summary="Click at (10, 10)")
    )
    assert decision.prompted, "an irreversible action was allowed without confirmation"


def test_click_summaries_name_the_target():
    """The confirmation is the last line of defence, so it has to say what will happen."""
    click = registry.get("click")
    element = registry.get("click_element")
    assert click is not None and element is not None

    assert "(400, 300)" in click.summarise({"x": 400, "y": 300})
    assert "Double-click" in click.summarise({"x": 1, "y": 2, "double": True})
    # Clicking by name is far more informative than a coordinate pair.
    assert "Minimize" in element.summarise({"name": "Minimize"})


def test_screen_reading_is_separate_from_screen_capture():
    """Reading element names is much less invasive than photographing the screen."""
    assert CAPABILITIES["screen.inspect"].level is Level.SAFE
    assert CAPABILITIES["screen.capture"].level is Level.MEDIUM
