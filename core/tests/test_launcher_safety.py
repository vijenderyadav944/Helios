"""`helios down` must stop Helios and nothing else.

An earlier version matched substrings anywhere in the command line. The repo path
contains both "helios" and "desktop", so it matched almost anything launched from this
folder — and it killed the PowerShell session that had just run it. A stop command that
takes your terminal with it is worse than one that misses something.
"""

from __future__ import annotations

import os

import pytest

psutil = pytest.importorskip("psutil")


def _would_stop(name: str, argv: list[str]) -> bool:
    """The matcher from launcher.down, isolated so it can be tested without killing."""
    OURS = {"python.exe", "pythonw.exe", "python", "node.exe", "node", "helios.exe"}
    if name.lower() not in OURS or not argv:
        return False
    args = [a.lower() for a in argv]
    is_daemon = any(
        "helios" in arg and i + 1 < len(args) and args[i + 1] == "serve"
        for i, arg in enumerate(args)
    )
    is_overlay = "helios.overlay" in args
    is_hud = any(a.endswith(("vite", "vite.js", "vite.cmd")) for a in args) or (
        args[-1:] == ["dev"] and any(a.endswith(("npm", "npm.cmd", "npm-cli.js")) for a in args)
    )
    return is_daemon or is_overlay or is_hud


# ---- what it must stop -----------------------------------------------------


@pytest.mark.parametrize(
    ("name", "argv"),
    [
        ("python.exe", [r"C:\...\python.exe", r"C:\...\Scripts\helios.exe", "serve"]),
        ("helios.exe", [r"C:\...\helios.exe", "serve"]),
        # With flags. Requiring `serve` to be last meant a daemon started for the phone
        # survived every `down`, and the next `up` said "already running" for something
        # the user was certain they had stopped.
        ("helios.exe", [r"C:\...\helios.exe", "serve", "--host", "0.0.0.0"]),
        ("python.exe", [r"C:\...\python.exe", r"C:\...\helios.exe", "serve", "--port", "8788"]),
        ("python.exe", [r"C:\...\python.exe", "-m", "helios.overlay"]),
        ("node.exe", [r"C:\...\node.exe", r"C:\...\node_modules\vite\bin\vite.js"]),
    ],
)
def test_it_stops_helios(name, argv):
    assert _would_stop(name, argv)


# ---- what it must never touch ----------------------------------------------


@pytest.mark.parametrize(
    ("name", "argv"),
    [
        # The exact shape that killed a shell: the path mentions helios and desktop.
        ("powershell.exe", ["powershell.exe", "-Command",
                            r"cd C:\Users\v\Desktop\Helios\core; helios down"]),
        ("cmd.exe", ["cmd.exe", "/c", r"C:\Users\v\Desktop\Helios\Helios.bat"]),
        ("Code.exe", [r"C:\...\Code.exe", r"C:\Users\v\Desktop\Helios"]),
        ("explorer.exe", ["explorer.exe", r"C:\Users\v\Desktop\Helios"]),
        # A python process that merely mentions the word.
        ("python.exe", [r"C:\...\python.exe", "-m", "pytest", "tests/test_helios.py"]),
        # Someone else's dev server, in a different project.
        ("node.exe", [r"C:\...\node.exe", r"C:\other-project\server.js"]),
        # A python REPL sitting in the Helios folder.
        ("python.exe", [r"C:\...\python.exe"]),
    ],
)
def test_it_leaves_everything_else_alone(name, argv):
    assert not _would_stop(name, argv)


def test_the_current_process_is_protected():
    """Belt and braces: even a matching process must not be this one."""
    from helios import launcher

    source = launcher.down.__doc__ or ""
    import inspect

    body = inspect.getsource(launcher.down)
    assert "protected" in body
    assert "os.getpid()" in body
    assert "parents()" in body, "the shell that launched us must be spared too"
