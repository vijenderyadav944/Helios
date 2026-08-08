"""`helios worker …` — the store, from a terminal.

Install is two prompts on purpose. The first shows what the package wants and why, in
the author's words; the second is the decision. A single `--yes` exists for scripts and
first-party packages, and it says plainly that it is granting everything.
"""

from __future__ import annotations

from pathlib import Path  # noqa: F401  (used by the scaffold command)

import typer

from helios.workforce.installed import InstallError, InstalledWorkers

worker_app = typer.Typer(help="Install and manage AI workers", no_args_is_help=True)

LEVEL_COLOUR = {0: typer.colors.GREEN, 1: typer.colors.GREEN,
                2: typer.colors.YELLOW, 3: typer.colors.RED}


def _store() -> InstalledWorkers:
    return InstalledWorkers()


@worker_app.command("list")
def list_workers(all_: bool = typer.Option(False, "--all", help="Include disabled workers")) -> None:
    """What is installed, and on what terms."""
    store = _store()
    workers = store.list(enabled_only=not all_)
    if not workers:
        typer.echo("No workers installed. Try: helios worker install ./workers/research-analyst")
        return

    for worker in workers:
        state = "" if worker["enabled"] else typer.style("  (disabled)", fg=typer.colors.YELLOW)
        typer.echo(f"{typer.style(worker['name'], bold=True)}  {worker['version']}{state}")
        typer.echo(f"  {worker['id']}  ·  {worker['category']}")
        if worker["granted"]:
            typer.echo(f"  granted: {', '.join(worker['granted'])}")
        if worker["withheld"]:
            # Surfaced, not hidden: a worker missing a permission it asked for will
            # behave differently, and this is where that becomes explicable.
            typer.echo(typer.style(
                f"  withheld: {', '.join(worker['withheld'])}", fg=typer.colors.YELLOW))
        typer.echo("")


@worker_app.command()
def install(
    source: str = typer.Argument(..., help="Path to a worker package"),
    yes: bool = typer.Option(False, "--yes", help="Grant everything the package asks for"),
) -> None:
    """Install a worker after reviewing what it may touch."""
    store = _store()
    try:
        pending = store.prepare(source)
    except InstallError as exc:
        typer.secho(str(exc), fg=typer.colors.RED)
        raise typer.Exit(1) from exc

    manifest = pending.package.manifest
    typer.echo("")
    typer.secho(f"{manifest.name} {manifest.version}", bold=True)
    typer.echo(f"{manifest.id}  ·  {manifest.author}  ·  {manifest.license}")
    typer.echo(f"\n{manifest.description.strip()}\n")
    if pending.upgrade_from:
        typer.echo(f"Upgrading from {pending.upgrade_from}.\n")

    review = pending.new_permissions
    if not review:
        typer.echo("It asks for no permissions at all.")
    else:
        typer.secho("It is asking to:", bold=True)
        for row in review:
            colour = LEVEL_COLOUR.get(row["level"], typer.colors.RED)
            tag = typer.style(f"L{row['level']}", fg=colour, bold=True)
            typer.echo(f"  {tag} {row['capability']}")
            typer.echo(f"      {row['reason']}")
            if row["scope"]:
                typer.echo(f"      limited to: {', '.join(row['scope'])}")
        typer.echo("")

    approved = {row["capability"] for row in review}
    if review and not yes:
        if not typer.confirm("Grant all of these?", default=False):
            # Partial grants are supported by the store; offering them interactively
            # here would turn one decision into N, which is how people stop reading.
            typer.echo("Nothing was installed. Grant a subset from the Marketplace if "
                       "you want only some of these.")
            raise typer.Exit(1)

    try:
        result = store.commit(pending, approved, source=str(source))
    except InstallError as exc:
        typer.secho(str(exc), fg=typer.colors.RED)
        raise typer.Exit(1) from exc

    typer.secho(f"Installed {result['name']} {result['version']}.", fg=typer.colors.GREEN)


@worker_app.command()
def uninstall(
    worker_id: str = typer.Argument(...),
    purge: bool = typer.Option(False, "--purge", help="Also forget what it learned"),
) -> None:
    """Remove a worker. Its memory is kept unless you say otherwise."""
    if _store().uninstall(worker_id, purge_memory=purge):
        typer.secho(f"Uninstalled {worker_id}.", fg=typer.colors.GREEN)
        if not purge:
            typer.echo("Its memory was kept — reinstalling restores what it learned.")
    else:
        typer.secho(f"{worker_id} is not installed.", fg=typer.colors.YELLOW)
        raise typer.Exit(1)


@worker_app.command()
def search(
    term: str = typer.Argument("", help="Name, id or description"),
    category: str = typer.Option("", "--category"),
) -> None:
    """Search installed workers."""
    found = _store().search(term, category)
    if not found:
        typer.echo("Nothing matched.")
        return
    for worker in found:
        typer.echo(f"{worker['id']:<28} {worker['name']:<24} {worker['description'][:60]}")


@worker_app.command()
def enable(worker_id: str) -> None:
    """Allow a worker to run again."""
    _ok(_store().set_enabled(worker_id, True), worker_id, "Enabled")


@worker_app.command()
def disable(worker_id: str) -> None:
    """Stop a worker running without uninstalling it."""
    _ok(_store().set_enabled(worker_id, False), worker_id, "Disabled")


@worker_app.command()
def info(worker_id: str) -> None:
    """Everything recorded about one installed worker."""
    try:
        worker = _store().describe(worker_id)
    except InstallError as exc:
        typer.secho(str(exc), fg=typer.colors.RED)
        raise typer.Exit(1) from exc

    typer.secho(f"{worker['name']} {worker['version']}", bold=True)
    for label, key in (("id", "id"), ("category", "category"), ("digest", "digest")):
        typer.echo(f"  {label:<10} {worker[key]}")
    typer.echo(f"  enabled    {worker['enabled']}")
    typer.echo(f"  granted    {', '.join(worker['granted']) or 'nothing'}")
    if worker["withheld"]:
        typer.echo(f"  withheld   {', '.join(worker['withheld'])}")


SCAFFOLD_YAML = """\
apiVersion: workforce/v1
id: {id}
name: {name}
version: 0.1.0
author: {author}
license: Apache-2.0
category: {category}

description: >
  One clear sentence about what this worker does. This is what people read in the
  store, so write it for them and not for you.

runtime:
  sdk: ">=1.0,<2.0"
  entrypoint: worker.py:{cls}

identity:
  role: What this worker is
  voice: how it talks, and what it refuses to guess about

goals:
  - The thing it should always do
  - The mistake it should never make

permissions:
  # Every permission needs a reason, in your words. It is shown at install time, and
  # "required" is not a reason someone can make a decision from.
  - id: memory.read
    reason: Recall what the user has already told me

memory:
  global: read
  project: write
  private: write

skills: []
tools:
  - do_something
"""

SCAFFOLD_PY = '''\
"""{name} — a Helios worker."""

from __future__ import annotations

from helios_worker import Question, TaskResult, Worker, tool


class {cls}(Worker):
    id = "{id}"

    @tool(
        "Say what this does, written for a model choosing between tools",
        permissions=["memory.read"],
    )
    async def do_something(self, ctx, subject: str) -> dict:
        # Everything reaches the machine through ctx: ctx.files, ctx.browser,
        # ctx.memory, ctx.think. Importing os or requests here would be refused.
        known = await ctx.memory.recall(subject)
        return {{"subject": subject, "recalled": len(known)}}

    async def on_task(self, ctx, task):
        subject = task.get("subject") or task.goal
        if not subject:
            # Ask rather than guess. The answer comes back to this step.
            return Question("What should I work on?")
        found = await self.do_something(ctx, subject)
        return TaskResult(summary=f"Looked at {{subject}}.", data=found)
'''

SCAFFOLD_TEST = '''\
"""Tests for {name}. No Helios, no daemon, no model spend."""

from helios_worker.testing import fake_context

from worker import {cls}


async def test_it_asks_rather_than_guessing():
    from helios_worker.messages import TaskRequest

    outcome = await {cls}().on_task(fake_context(), TaskRequest(goal=""))

    assert outcome.kind == "question"
'''


@worker_app.command("new")
def new_worker(
    worker_id: str = typer.Argument(..., help="Reverse-DNS id, e.g. acme.reviewer"),
    name: str = typer.Option("", "--name", help="Display name"),
    category: str = typer.Option("productivity", "--category"),
    author: str = typer.Option("", "--author"),
    into: str = typer.Option("workers", "--into", help="Folder to create it in"),
) -> None:
    """Scaffold a new worker package you can edit and install."""
    from helios.workforce.manifest import CATEGORIES, WORKER_ID

    if not WORKER_ID.match(worker_id):
        typer.secho(
            f"'{worker_id}' is not a valid id. Use reverse-DNS, lowercase, at least two "
            f"parts — for example 'acme.reviewer'.",
            fg=typer.colors.RED,
        )
        raise typer.Exit(1)
    if category not in CATEGORIES:
        typer.secho(f"Category must be one of: {', '.join(CATEGORIES)}", fg=typer.colors.RED)
        raise typer.Exit(1)

    display = name or worker_id.split(".")[-1].replace("-", " ").title()
    cls = "".join(part.title() for part in worker_id.replace(".", " ").replace("-", " ").split())
    folder = Path(into) / worker_id.replace(".", "-")

    if folder.exists():
        typer.secho(f"{folder} already exists.", fg=typer.colors.RED)
        raise typer.Exit(1)

    folder.mkdir(parents=True)
    fields = {"id": worker_id, "name": display, "cls": cls, "category": category,
              "author": author or "you"}
    (folder / "worker.yaml").write_text(SCAFFOLD_YAML.format(**fields), encoding="utf-8")
    (folder / "worker.py").write_text(SCAFFOLD_PY.format(**fields), encoding="utf-8")
    (folder / "test_worker.py").write_text(SCAFFOLD_TEST.format(**fields), encoding="utf-8")

    typer.secho(f"Created {folder}", fg=typer.colors.GREEN)
    typer.echo("\n  1. Edit worker.yaml — the description and permissions are what people read")
    typer.echo("  2. Edit worker.py  — add your tools")
    typer.echo(f"  3. helios worker publish {folder}   (checks it the way a registry would)")
    typer.echo(f"  4. helios worker install {folder}")


@worker_app.command()
def publish(path: str = typer.Argument(...)) -> None:
    """Validate a package the way a registry would before accepting it."""
    from helios.workforce.package import PackageError, WorkerPackage

    try:
        package = WorkerPackage.open(path)
        package.load()
    except PackageError as exc:
        typer.secho("This package would be rejected:", fg=typer.colors.RED, bold=True)
        typer.echo(f"  {exc}")
        raise typer.Exit(1) from exc

    typer.secho(f"{package.manifest.summary()} — valid.", fg=typer.colors.GREEN)
    typer.echo(f"  digest {package.digest}")
    typer.echo(f"  tools  {', '.join(sorted(package.load().tools())) or 'none'}")
    typer.echo("\nRemote publishing is not wired up yet — this checks the package the "
               "way a registry would.")


def _ok(changed: bool, worker_id: str, verb: str) -> None:
    if changed:
        typer.secho(f"{verb} {worker_id}.", fg=typer.colors.GREEN)
    else:
        typer.secho(f"{worker_id} is not installed.", fg=typer.colors.YELLOW)
        raise typer.Exit(1)
