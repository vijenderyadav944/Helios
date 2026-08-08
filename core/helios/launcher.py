"""`helios up` — start everything and open it.

One command, because three terminals is a tax the user pays every single day. It starts
the daemon, starts the HUD dev server, waits until each is genuinely answering, and
opens the browser.

"Genuinely answering" is the point. Starting a process and opening a browser a second
later shows an error page often enough to be infuriating, and teaches people to refresh
blindly rather than read what is on screen.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import typer

DAEMON_URL = "http://127.0.0.1:8787/api/health"
HUD_URL = "http://localhost:5173"
STARTUP_BUDGET = 90.0


def _repo_root() -> Path:
    # helios/launcher.py -> helios -> core -> repo
    return Path(__file__).resolve().parent.parent.parent


def _listening(url: str, timeout: float = 1.5) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=timeout):
            return True
    except urllib.error.HTTPError:
        return True          # answered, just not with 200 — it is up
    except Exception:
        return False


def _wait_for(url: str, label: str, budget: float) -> bool:
    deadline = time.time() + budget
    while time.time() < deadline:
        if _listening(url):
            return True
        time.sleep(0.5)
    typer.secho(f"  {label} did not answer within {budget:.0f}s", fg=typer.colors.RED)
    return False


def up(
    no_hud: bool = typer.Option(False, "--no-hud", help="Daemon only"),
    no_open: bool = typer.Option(False, "--no-open", help="Do not open the browser"),
) -> None:
    """Start the daemon and the HUD, then open Helios."""
    root = _repo_root()
    core = root / "core"
    hud = root / "apps" / "desktop"

    typer.secho("HELIOS", bold=True)

    # --- daemon ---------------------------------------------------------
    if _listening(DAEMON_URL):
        typer.echo("  daemon      already running")
    else:
        typer.echo("  daemon      starting…")
        executable = shutil.which("helios") or str(Path(sys.executable).with_name("helios.exe"))
        creation = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        subprocess.Popen(
            [executable, "serve"],
            cwd=str(core),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=creation,
        )
        if not _wait_for(DAEMON_URL, "daemon", STARTUP_BUDGET):
            typer.secho(
                "  Start it on its own to see why:  cd core && .venv\\Scripts\\helios serve",
                fg=typer.colors.YELLOW,
            )
            raise typer.Exit(1)
        typer.secho("  daemon      ready  127.0.0.1:8787", fg=typer.colors.GREEN)

    # --- hud ------------------------------------------------------------
    if not no_hud:
        if _listening(HUD_URL):
            typer.echo("  hud         already running")
        elif not (hud / "package.json").exists():
            typer.secho(f"  hud         not found at {hud}", fg=typer.colors.YELLOW)
        elif not (hud / "node_modules").exists():
            typer.secho("  hud         dependencies missing — run: npm install --prefix apps/desktop",
                        fg=typer.colors.YELLOW)
        else:
            typer.echo("  hud         starting…")
            npm = shutil.which("npm") or "npm"
            subprocess.Popen(
                [npm, "run", "dev"],
                cwd=str(hud),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                shell=os.name == "nt",       # npm is a .cmd shim on Windows
            )
            if _wait_for(HUD_URL, "hud", STARTUP_BUDGET):
                typer.secho(f"  hud         ready  {HUD_URL}", fg=typer.colors.GREEN)

    # --- what is installed ----------------------------------------------
    try:
        from helios.workforce.installed import InstalledWorkers

        store = InstalledWorkers()
        workers = store.list(enabled_only=True)
        store.close()
        typer.echo(f"  workers     {len(workers)} installed"
                   + (f"  ({', '.join(w['id'] for w in workers[:4])}…)" if workers else ""))
    except Exception:
        pass

    typer.echo("")
    typer.secho(f"  Open {HUD_URL}", bold=True)
    typer.echo(f"  Workers       {HUD_URL}/#workers")
    typer.echo("  Voice         hold ctrl+shift+space, or say the wake word")
    typer.echo("  Stop          helios down")

    if not no_open and not no_hud:
        import webbrowser

        webbrowser.open(HUD_URL)


def down() -> None:
    """Stop the daemon, the HUD and the overlay."""
    import signal

    stopped = []
    try:
        import psutil
    except ImportError:
        typer.secho("psutil is not installed, so nothing could be stopped", fg=typer.colors.RED)
        raise typer.Exit(1) from None

    # Never stop this process or anything it is running inside. An earlier version
    # matched loosely and killed the terminal it had been launched from — a stop
    # command that takes your shell with it is worse than one that misses something.
    protected = {os.getpid()}
    try:
        for ancestor in psutil.Process(os.getpid()).parents():
            protected.add(ancestor.pid)
    except Exception:
        pass

    # Only these can ever be Helios. A shell, an editor or an explorer window can sit
    # in the same folder and mention the same words, and none of them are ours to kill.
    OURS = {"python.exe", "pythonw.exe", "python", "node.exe", "node", "helios.exe"}

    for process in psutil.process_iter(["pid", "name", "cmdline", "exe"]):
        if process.info["pid"] in protected:
            continue
        if (process.info.get("name") or "").lower() not in OURS:
            continue
        argv = process.info.get("cmdline") or []
        if not argv:
            continue
        line = " ".join(argv)
        lowered = line.lower()

        # Matched on argument shape, not on substrings anywhere in the line: the repo
        # path contains "helios" and "desktop", so a bare `in` test matches almost
        # anything run from this folder — including the shell that ran `helios down`.
        args = [a.lower() for a in argv]
        is_daemon = args[-1:] == ["serve"] and any("helios" in a for a in args[:-1])
        is_overlay = "helios.overlay" in args
        is_hud = any(a.endswith(("vite", "vite.js", "vite.cmd")) for a in args) or (
            args[-1:] == ["dev"] and any(a.endswith(("npm", "npm.cmd", "npm-cli.js")) for a in args)
        )
        if is_daemon or is_overlay or is_hud:
            try:
                process.terminate()
                stopped.append(f"{process.info['pid']} {line[:48]}")
            except Exception:
                continue

    if stopped:
        for entry in stopped:
            typer.echo(f"  stopped {entry}")
        typer.secho(f"Stopped {len(stopped)} process(es).", fg=typer.colors.GREEN)
    else:
        typer.echo("Nothing was running.")
