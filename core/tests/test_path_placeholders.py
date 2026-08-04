"""A model that does not know the home folder invents one.

Observed: asked to look in Documents, the planner emitted
`C:\\Users\\YourUsername\\Documents`, which failed with "does not exist" — wording that
sends the user looking for a missing folder instead of at the real cause. Two defences:
the orchestrator now states the real folders in the prompt, and `_resolve` names a
placeholder for what it is and says what to use instead.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from helios.skills.files import _resolve
from helios.skills.registry import SkillError


@pytest.mark.parametrize(
    "raw",
    [
        r"C:\Users\YourUsername\Documents",
        r"C:\Users\username\Downloads",
        r"C:\Users\<your-user>\Desktop",
        r"C:\Users\{user}\Documents",
        "/home/yourname/notes",
        "/path/to/file.txt",
    ],
)
def test_placeholder_paths_are_named_as_such(raw):
    with pytest.raises(SkillError) as exc:
        _resolve(raw)

    message = str(exc.value)
    assert "placeholder" in message.lower()
    # The error has to carry the answer, or the model just guesses again next round.
    assert str(Path.home()) in message


@pytest.mark.parametrize(
    "raw",
    [
        r"C:\Users\vijen\Documents",
        "~/Documents",
        "%LOCALAPPDATA%",
    ],
)
def test_real_paths_still_resolve(raw):
    assert isinstance(_resolve(raw), Path)


def test_a_real_folder_named_like_a_placeholder_is_not_rejected():
    """The rule matches whole path segments, so 'Examples' and 'usernames.csv' pass."""
    assert isinstance(_resolve(r"C:\data\Examples\report.txt"), Path)
    assert isinstance(_resolve(r"C:\data\usernames.csv"), Path)


def test_the_context_block_states_the_real_folders():
    from helios.orchestrator import _places

    block = _places()
    assert str(Path.home()) in block
    assert "never a placeholder" in block
