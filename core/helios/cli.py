"""`helios` — command line control for the daemon."""

from __future__ import annotations

import asyncio
import logging
import time

import typer
from rich.console import Console
from rich.table import Table

from helios import __version__
from helios.config import Settings, data_dir, delete_secret, get_secret, mask, set_secret

app = typer.Typer(help="HELIOS — open-source AI Operating System", no_args_is_help=True)
providers_app = typer.Typer(help="Connect and inspect AI providers", no_args_is_help=True)
voice_app = typer.Typer(help="Voice engines and settings", no_args_is_help=True)
audit_app = typer.Typer(help="Inspect the action audit log", no_args_is_help=True)
devices_app = typer.Typer(help="Paired devices", no_args_is_help=True)
memory_app = typer.Typer(help="The Obsidian vault Helios remembers into", no_args_is_help=True)
app.add_typer(providers_app, name="providers")
app.add_typer(voice_app, name="voice")
app.add_typer(audit_app, name="audit")
app.add_typer(memory_app, name="memory")
app.add_typer(devices_app, name="devices")

from helios.launcher import down as _down  # noqa: E402
from helios.launcher import up as _up  # noqa: E402
from helios.workforce.cli import worker_app  # noqa: E402  (typer apps register on import)

app.add_typer(worker_app, name="worker")
app.command("up")(_up)
app.command("down")(_down)

console = Console()

TIER_LABEL = {0: "[green]on-device[/]", 1: "[yellow]self-hosted[/]", 2: "[red]cloud[/]"}


@app.command()
def serve(
    host: str = typer.Option("127.0.0.1", help="Bind address. Leave on loopback."),
    port: int = typer.Option(8787),
    reload: bool = typer.Option(False, "--reload", help="Auto-reload on code changes"),
    log_level: str = typer.Option("info"),
) -> None:
    """Start the orchestrator daemon."""
    import uvicorn

    logging.basicConfig(
        level=getattr(logging, log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)-7s %(name)s  %(message)s",
        datefmt="%H:%M:%S",
    )

    if host not in ("127.0.0.1", "localhost", "::1"):
        console.print(
            f"[yellow]warning[/] binding to {host} exposes the daemon beyond this "
            f"machine. Anything that can reach it can drive your system."
        )

    # Check the port before anything else. Starting fourteen agents and downloading a
    # speech model only to fail on bind wastes a minute, and worse: importing the API
    # writes a fresh token if one is missing, which locks out every client of the
    # daemon that is already running on that port.
    if _port_in_use(host, port):
        console.print(f"[red]port {port} is already in use[/] — Helios may already be running.")
        console.print(f"Check http://{host}:{port}/api/health, or start this one on another port:")
        console.print(f"  [bold]helios serve --port {port + 1}[/]")
        raise typer.Exit(1)

    console.print(f"[bold]HELIOS[/] {__version__}  ->  http://{host}:{port}")
    console.print(f"data: {data_dir()}")
    uvicorn.run(
        "helios.api.server:app", host=host, port=port, reload=reload, log_level=log_level
    )


def _port_in_use(host: str, port: int) -> bool:
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(0.4)
        return probe.connect_ex(("127.0.0.1" if host == "localhost" else host, port)) == 0


@app.command()
def token() -> None:
    """Print the API token. Needed only when calling the API by hand."""
    from helios.api.server import load_token

    console.print(load_token())


@app.command()
def version() -> None:
    console.print(f"HELIOS {__version__}")


# ---- providers ------------------------------------------------------------


@providers_app.command("list")
def providers_list(
    connected: bool = typer.Option(False, "--connected", help="Only connected providers"),
    local: bool = typer.Option(False, "--local", help="Only on-device providers"),
) -> None:
    """Show the provider catalog and what is connected."""
    from helios.providers import model_router as router

    table = Table(title="AI providers", header_style="bold")
    table.add_column("id")
    table.add_column("name")
    table.add_column("tier")
    table.add_column("status")
    table.add_column("model")
    table.add_column("capabilities", style="dim")

    for conn in router.connections():
        if connected and not conn.usable:
            continue
        if local and conn.spec.tier != 0:
            continue
        if conn.usable:
            status = "[green]connected[/]"
        elif conn.configured:
            status = "[yellow]configured, off[/]"
        elif conn.spec.needs_key:
            status = "[dim]needs key[/]"
        else:
            status = "[dim]available[/]"
        table.add_row(
            conn.id,
            conn.spec.name,
            TIER_LABEL.get(conn.spec.tier, "?"),
            status,
            conn.default_model or "—",
            ",".join(sorted(conn.spec.capabilities)),
        )

    console.print(table)
    console.print(
        "\nConnect one:  [bold]helios providers connect ollama[/]  "
        "(no key needed)  or  [bold]helios providers connect openrouter --key sk-or-...[/]"
    )


@providers_app.command("connect")
def providers_connect(
    provider_id: str,
    key: str = typer.Option(None, "--key", help="API key. Stored in the OS credential store."),
    url: str = typer.Option(None, "--url", help="Override the endpoint"),
    model: str = typer.Option(None, "--model", help="Default model"),
) -> None:
    """Connect a provider and enable it."""
    from helios.config import ProviderConfig
    from helios.providers import catalog, model_router as router

    spec = catalog.get(provider_id)
    if spec is None:
        console.print(f"[red]unknown provider '{provider_id}'[/]")
        console.print("Run [bold]helios providers list[/] to see the catalog.")
        raise typer.Exit(1)

    if spec.needs_key and not key and not get_secret(provider_id):
        console.print(f"[red]{spec.name} needs an API key[/] — pass --key")
        if spec.docs:
            console.print(f"Get one at {spec.docs}")
        raise typer.Exit(1)

    settings = Settings.load()
    cfg = settings.providers.get(provider_id) or ProviderConfig()
    if key:
        set_secret(provider_id, key)
    if url:
        cfg.base_url = url
    if model:
        cfg.default_model = model
    cfg.enabled = True
    settings.providers[provider_id] = cfg
    settings.save()
    router.reload(settings)

    ok, detail = asyncio.run(router.test(provider_id))
    mark = "[green]ok[/]" if ok else "[red]failed[/]"
    console.print(f"{spec.name}: {mark} — {detail}")
    if not ok:
        raise typer.Exit(1)


@providers_app.command("disconnect")
def providers_disconnect(provider_id: str) -> None:
    """Disable a provider and delete its stored key."""
    settings = Settings.load()
    settings.providers.pop(provider_id, None)
    settings.save()
    delete_secret(provider_id)
    console.print(f"disconnected {provider_id}")


@providers_app.command("test")
def providers_test(provider_id: str) -> None:
    """Check that a provider is reachable and the key works."""
    from helios.providers import model_router as router

    ok, detail = asyncio.run(router.test(provider_id))
    console.print(f"{provider_id}: {'[green]ok[/]' if ok else '[red]failed[/]'} — {detail}")
    if not ok:
        raise typer.Exit(1)


@providers_app.command("models")
def providers_models(provider_id: str, limit: int = 40) -> None:
    """List models a connected provider offers."""
    from helios.providers import model_router as router

    try:
        models = asyncio.run(router.list_models(provider_id, refresh=True))
    except Exception as exc:
        console.print(f"[red]{exc}[/]")
        raise typer.Exit(1) from exc

    if not models:
        console.print("no models reported")
        return
    table = Table(header_style="bold")
    table.add_column("model")
    table.add_column("context", justify="right")
    for m in models[:limit]:
        table.add_row(m.id, str(m.context) if m.context else "—")
    console.print(table)
    if len(models) > limit:
        console.print(f"[dim]... and {len(models) - limit} more[/]")


@providers_app.command("key")
def providers_key(provider_id: str) -> None:
    """Show the masked stored key for a provider."""
    console.print(mask(get_secret(provider_id)) or "[dim]no key stored[/]")


@providers_app.command("route")
def providers_route() -> None:
    """Show which provider handles each class of work right now."""
    from helios.providers import model_router as router

    table = Table(title="Routing", header_style="bold")
    table.add_column("task")
    table.add_column("provider")
    table.add_column("model")
    table.add_column("tier")
    table.add_column("why", style="dim")

    for task in ("conversation", "reasoning", "code", "vision", "embedding", "fast"):
        try:
            route = router.resolve(task)  # type: ignore[arg-type]
            table.add_row(
                task,
                route.provider,
                route.model,
                TIER_LABEL.get(route.tier, "?"),
                route.reason,
            )
        except Exception as exc:
            table.add_row(task, "[red]—[/]", "—", "—", str(exc)[:60])
    console.print(table)


# ---- voice ----------------------------------------------------------------


@voice_app.command("status")
def voice_status() -> None:
    """Show which speech engines can run right now."""
    from helios.voice import stt, tts
    from helios.voice import wake

    settings = Settings.load()
    console.print(
        f"[bold]speech to text[/]  {settings.voice.stt_provider} / {settings.voice.stt_model}"
    )
    table = Table(header_style="bold")
    table.add_column("engine")
    table.add_column("tier")
    table.add_column("ready")
    table.add_column("detail", style="dim")
    for info in stt.available().values():
        table.add_row(
            info["name"],
            TIER_LABEL.get(info["tier"], "?"),
            "[green]yes[/]" if info["ready"] else "[dim]no[/]",
            info["reason"],
        )
    console.print(table)

    console.print(
        f"\n[bold]text to speech[/]  {settings.voice.tts_provider} / {settings.voice.tts_voice}"
    )
    table = Table(header_style="bold")
    table.add_column("engine")
    table.add_column("tier")
    table.add_column("ready")
    table.add_column("detail", style="dim")
    for info in tts.available().values():
        table.add_row(
            info["name"],
            TIER_LABEL.get(info["tier"], "?"),
            "[green]yes[/]" if info["ready"] else "[dim]no[/]",
            info["reason"],
        )
    console.print(table)

    w = wake.available()
    console.print(
        f"\n[bold]wake word[/]  '{settings.voice.wake_word}' — "
        f"{'[green]ready[/]' if w['ready'] else '[dim]' + w['reason'] + '[/]'}"
    )


@voice_app.command("overlay")
def voice_overlay(
    corner: str = typer.Option("bottom-right", help="bottom-right, bottom-left, top-right, top-left"),
    demo: bool = typer.Option(False, "--demo", help="Cycle the states so you can see it"),
) -> None:
    """Run the floating listening indicator on its own."""
    from helios.overlay import main

    console.print(f"overlay running in the {corner}. Ctrl+C to stop.")
    main(corner, demo=demo)


@voice_app.command("hotkey")
def voice_hotkey(
    combination: str = typer.Argument(None, help="e.g. ctrl+shift+space"),
    disable: bool = typer.Option(False, "--disable", help="Turn the hotkey off"),
) -> None:
    """Show or change the system-wide voice hotkey."""
    from helios.hotkey import HotkeyError, parse

    settings = Settings.load()
    if disable:
        settings.voice.hotkey_enabled = False
        settings.save()
        console.print("voice hotkey disabled")
        return

    if combination:
        try:
            parse(combination)
        except HotkeyError as exc:
            console.print(f"[red]{exc}[/]")
            raise typer.Exit(1) from exc
        settings.voice.hotkey = combination
        settings.voice.hotkey_enabled = True
        settings.save()
        console.print(f"voice hotkey set to [bold]{combination}[/] — restart the daemon")
        return

    state = "enabled" if settings.voice.hotkey_enabled else "disabled"
    console.print(f"voice hotkey: [bold]{settings.voice.hotkey}[/] ({state})")
    console.print("Press it anywhere, speak, and stop — Helios acts and answers aloud.")


@voice_app.command("say")
def voice_say(text: str) -> None:
    """Synthesise a phrase and play it. Useful for checking a voice."""
    import tempfile
    from pathlib import Path

    from helios.voice import tts

    settings = Settings.load()
    speech = asyncio.run(
        tts.synthesize(
            text,
            engine=settings.voice.tts_provider,
            voice=settings.voice.tts_voice,
            speed=settings.voice.tts_speed,
        )
    )
    out = Path(tempfile.gettempdir()) / f"helios_say.{speech.fmt}"
    out.write_bytes(speech.audio)
    console.print(f"{speech.engine} / {speech.voice} -> {out}")
    import os

    if hasattr(os, "startfile"):
        os.startfile(out)  # type: ignore[attr-defined]


# ---- audit ----------------------------------------------------------------


@audit_app.command("verify")
def audit_verify() -> None:
    """Check the audit log's hash chain is unbroken."""
    from helios.permissions import audit_log

    ok, broken = audit_log.verify()
    if ok:
        console.print(f"[green]audit log intact[/] — {audit_log.path}")
    else:
        console.print(f"[red]audit log broken at record {broken}[/] — {audit_log.path}")
        raise typer.Exit(1)


@audit_app.command("repair")
def audit_repair(
    yes: bool = typer.Option(False, "--yes", help="Do not ask for confirmation")
) -> None:
    """Archive a broken log and start a fresh chain.

    A hash chain cannot be mended after the fact — that is what makes it worth having.
    This sets the old file aside intact so it can still be read, and starts a new one.
    """
    from helios.permissions import audit_log

    ok, broken = audit_log.verify()
    if ok:
        console.print("[green]the chain is intact[/] — nothing to repair")
        return

    console.print(f"[yellow]chain broken at record {broken}[/]")
    console.print("The old log will be kept, unmodified, alongside a new empty one.")
    if not yes and not typer.confirm("Archive it and start fresh?"):
        raise typer.Abort()

    archive = audit_log.rotate()
    console.print(f"archived to [bold]{archive}[/]")
    console.print(f"new chain started at {audit_log.path}")


@audit_app.command("tail")
def audit_tail(limit: int = 20) -> None:
    """Show the most recent audited actions."""
    from helios.permissions import audit_log

    records = audit_log.read(limit)
    if not records:
        console.print("[dim]no actions recorded yet[/]")
        return
    table = Table(header_style="bold")
    table.add_column("actor")
    table.add_column("capability")
    table.add_column("lvl", justify="right")
    table.add_column("outcome")
    table.add_column("summary", style="dim")
    colour = {
        "executed": "green",
        "denied": "red",
        "failed": "red",
        "prompted": "yellow",
        "undone": "cyan",
    }
    for r in records:
        c = colour.get(r["outcome"], "white")
        table.add_row(
            r["actor"],
            r["capability"],
            str(r["level"]),
            f"[{c}]{r['outcome']}[/]",
            r["summary"][:60],
        )
    console.print(table)


# ---- memory ---------------------------------------------------------------


def _vault():
    from helios.memory import Vault

    vault = Vault.resolve(Settings.load().memory.vault_path)
    vault.ensure()
    return vault


@memory_app.command("status")
def memory_status() -> None:
    """Show where memory lives and what is in it."""
    from helios.memory import MemoryIndex, detect_obsidian_vault

    vault = _vault()
    index = MemoryIndex(vault)
    index.sync()

    stats = vault.stats()
    console.print(f"[bold]vault[/]   {stats['root']}")
    console.print(f"[bold]notes[/]   {stats['folder']}")
    console.print(f"[bold]count[/]   {stats['notes']} notes, {stats['private']} private")
    console.print(f"[bold]links[/]   {stats['links']} wikilinks")

    detected = detect_obsidian_vault()
    if detected and str(detected) != stats["root"]:
        console.print(f"\n[dim]Obsidian's current vault is {detected}[/]")
        console.print("[dim]Point Helios at it with:  helios memory vault <path>[/]")
    elif not detected:
        console.print(
            "\n[dim]Obsidian is not installed. The vault is plain markdown and works "
            "without it — open the folder in Obsidian any time.[/]"
        )

    if stats["byType"]:
        table = Table(header_style="bold")
        table.add_column("type")
        table.add_column("notes", justify="right")
        for note_type, count in sorted(stats["byType"].items()):
            table.add_row(note_type, str(count))
        console.print(table)
    index.close()


@memory_app.command("vault")
def memory_vault(path: str) -> None:
    """Point Helios at a different vault folder."""
    from pathlib import Path

    from helios.memory import Vault

    target = Path(path).expanduser()
    if target.exists() and not target.is_dir():
        console.print(f"[red]{target} is not a folder[/]")
        raise typer.Exit(1)

    settings = Settings.load()
    settings.memory.vault_path = str(target)
    settings.save()

    vault = Vault(target)
    vault.ensure()
    console.print(f"memory vault set to [bold]{vault.root}[/]")
    console.print(f"notes will be written to {vault.helios}")


@memory_app.command("search")
def memory_search(query: str, limit: int = 8) -> None:
    """Keyword search across everything Helios remembers."""
    from helios.memory import MemoryIndex

    vault = _vault()
    index = MemoryIndex(vault)
    index.sync()
    hits = index.keyword(query, limit)
    index.close()

    if not hits:
        console.print("[dim]nothing found[/]")
        return
    for hit in hits:
        lock = " [red]private[/]" if hit.privacy == "private" else ""
        console.print(f"[bold]{hit.title}[/] [dim]({hit.type})[/]{lock}")
        console.print(f"  [dim]{hit.snippet}[/]\n")


@memory_app.command("remember")
def memory_remember(
    title: str,
    body: str,
    note_type: str = typer.Option("fact", "--type"),
    private: bool = typer.Option(False, "--private", help="Never send this to a cloud model"),
) -> None:
    """Write a note into the vault."""
    vault = _vault()
    note = vault.upsert(
        title=title,
        body=body,
        note_type=note_type,  # type: ignore[arg-type]
        privacy="private" if private else "normal",
    )
    console.print(f"wrote [bold]{note.path}[/]")


@memory_app.command("open")
def memory_open() -> None:
    """Open the vault folder."""
    import os

    vault = _vault()
    if hasattr(os, "startfile"):
        os.startfile(vault.helios)  # type: ignore[attr-defined]
    console.print(str(vault.helios))


# ---- devices --------------------------------------------------------------


@devices_app.command("list")
def devices_list() -> None:
    """Show every paired device and what it may do."""
    from helios.mesh import device_registry as registry

    devices = registry.snapshot()
    if not devices:
        console.print("[dim]nothing paired yet[/] — run [bold]helios devices pair[/]")
        return

    table = Table(header_style="bold")
    table.add_column("name")
    table.add_column("kind")
    table.add_column("state")
    table.add_column("last seen")
    table.add_column("granted", style="dim")
    for d in devices:
        state = "[red]revoked[/]" if d["revoked"] else (
            "[green]online[/]" if d["online"] else "[dim]offline[/]"
        )
        seen = (
            time.strftime("%H:%M", time.localtime(d["lastSeen"])) if d["lastSeen"] else "never"
        )
        table.add_row(d["name"], d["kind"], state, seen, ", ".join(d["grants"]))
    console.print(table)


@devices_app.command("pair")
def devices_pair() -> None:
    """Open a pairing window and print the code to type on the other device."""
    import asyncio as _asyncio

    from helios.mesh import pairing_session as pairing

    session = _asyncio.run(pairing.begin())
    console.print(f"\n  pairing code:  [bold]{session.code}[/]\n")
    console.print(f"valid for {session.seconds_left}s. On the other device:")
    console.print(
        "  [bold]python companion.py pair --host <this-machine-ip> "
        f"--code {session.code} --name \"My Phone\"[/]\n"
    )
    console.print(
        "[yellow]note[/] the daemon binds to loopback by default, which another device "
        "cannot reach. Start it with [bold]helios serve --host 0.0.0.0[/] to allow this, "
        "and only on a network you trust."
    )
    console.print(
        "[dim]This command opens the window in its own process — the running daemon has "
        "its own. Use the HUD, or the API, to pair against the live one.[/]"
    )


@devices_app.command("revoke")
def devices_revoke(
    device_id: str = typer.Argument(None, help="Device id, or --all"),
    all_devices: bool = typer.Option(False, "--all", help="Emergency disconnect"),
) -> None:
    """Cut a device off. Revoked rather than deleted, so the audit trail still names it."""
    from helios.mesh import device_registry as registry

    if all_devices:
        count = registry.revoke_all()
        console.print(f"[red]revoked {count} devices[/]")
        return
    if not device_id:
        console.print("[red]give a device id, or --all[/]")
        raise typer.Exit(1)
    if registry.revoke(device_id):
        console.print(f"revoked {device_id}")
    else:
        console.print(f"[red]no device {device_id}[/]")
        raise typer.Exit(1)


if __name__ == "__main__":
    app()
