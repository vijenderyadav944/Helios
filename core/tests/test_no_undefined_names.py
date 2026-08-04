"""No module may reference a name it never defined or imported.

`skills/desktop.py` called `os.startfile` and `os.path.expandvars` without importing
`os`. Nothing caught it: the module imported fine, registered its skills fine, and the
whole suite passed, because a NameError inside a function body only happens when that
line runs. The user found it instead — "Search spotify for 'bairan'" came back as
`NameError: name 'os' is not defined`.

Every skill is a branch that only executes when someone asks for that exact thing, so
"the tests pass" will never mean "every line has been run". A static check does hold
across all of them at once, which is why this is a test rather than a habit.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

pyflakes = pytest.importorskip(
    "pyflakes", reason="pip install pyflakes — needed for the undefined-name check"
)

PACKAGE = Path(__file__).resolve().parent.parent / "helios"

# Categories that are real bugs rather than tidiness. Unused imports are deliberate in
# places (the skill packages import their submodules purely to register them), so this
# stays narrow on purpose: everything here would raise at runtime.
FATAL = (
    "undefined name",
    "undefined local",
    "syntax error",
    "redefinition of unused",  # two defs of one name — the first is silently dead
)


def _findings() -> list[str]:
    result = subprocess.run(
        [sys.executable, "-m", "pyflakes", str(PACKAGE)],
        capture_output=True,
        text=True,
    )
    return [line for line in result.stdout.splitlines() if line.strip()]


def test_no_undefined_names_anywhere_in_the_package():
    offenders = [
        line for line in _findings() if any(kind in line.lower() for kind in FATAL)
    ]

    assert not offenders, (
        "these would raise at runtime the moment the line is reached:\n  "
        + "\n  ".join(offenders)
    )


def test_the_check_is_actually_looking_at_the_package(tmp_path):
    """A check that silently inspects nothing passes forever. Prove it catches one."""
    broken = PACKAGE.parent / "_pyflakes_canary.py"
    broken.write_text("def go():\n    return undefined_thing_xyz\n", encoding="utf-8")
    try:
        result = subprocess.run(
            [sys.executable, "-m", "pyflakes", str(broken)],
            capture_output=True,
            text=True,
        )
        assert "undefined name" in result.stdout.lower(), result.stdout
    finally:
        broken.unlink(missing_ok=True)
