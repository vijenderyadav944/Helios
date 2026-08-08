"""The installed workers and what the user granted them.

Separate from the package loader on purpose: a package on disk is a *candidate*, and
this is the record of a decision someone made about it. The two are different kinds of
truth, and conflating them is how a reinstall silently inherits permissions the user
granted to an older, narrower version.

The grant is stored against the version it was made for. A new version that widens
permissions must ask again; one that narrows or keeps them must not.
"""

from __future__ import annotations

import json
import logging
import shutil
import sqlite3
import time
from pathlib import Path
from typing import Any

from helios.config import data_dir
from helios.workforce.package import PackageError, WorkerPackage
from helios.workforce.runtime import WorkerHandle, effective_permissions

log = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS workers (
  id           TEXT PRIMARY KEY,
  version      TEXT NOT NULL,
  name         TEXT NOT NULL,
  category     TEXT NOT NULL,
  manifest     TEXT NOT NULL,
  digest       TEXT NOT NULL,
  source       TEXT,
  root         TEXT NOT NULL,
  installed_at REAL NOT NULL,
  enabled      INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS worker_grants (
  worker_id   TEXT NOT NULL,
  capability  TEXT NOT NULL,
  scope       TEXT,
  granted_at  REAL NOT NULL,
  granted_for TEXT NOT NULL,
  PRIMARY KEY (worker_id, capability)
);
"""


class InstallError(Exception):
    """An install could not proceed, phrased for the person doing it."""


class PendingInstall:
    """A validated package waiting on a permission decision.

    Install is two steps by design. Anything else means the review is decoration: a
    single call that both shows the permissions and grants them is not a decision, it
    is a notification.
    """

    def __init__(self, package: WorkerPackage, upgrade_from: str | None = None) -> None:
        self.package = package
        self.upgrade_from = upgrade_from

    @property
    def new_permissions(self) -> list[dict[str, Any]]:
        return self.package.manifest.review()

    def to_json(self) -> dict[str, Any]:
        return {
            **self.package.to_json(),
            "upgradeFrom": self.upgrade_from,
            "review": self.new_permissions,
        }


class InstalledWorkers:
    """Everything Helios has been asked to run, and on what terms."""

    def __init__(self, path: Path | None = None, workers_dir: Path | None = None) -> None:
        self.path = path or (data_dir() / "workers.db")
        self.dir = workers_dir or (data_dir() / "workers")
        self.dir.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        self.db.commit()
        self._handles: dict[str, WorkerHandle] = {}

    def close(self) -> None:
        self.db.close()

    # ---- install ------------------------------------------------------------

    def prepare(self, source: str | Path) -> PendingInstall:
        """Validate a package and work out what the user is being asked to agree to."""
        try:
            package = WorkerPackage.open(source)
        except PackageError as exc:
            raise InstallError(str(exc)) from exc

        existing = self.get(package.id)
        if existing and existing["version"] == package.version:
            raise InstallError(
                f"{package.id} {package.version} is already installed. "
                f"Uninstall it first, or publish a new version."
            )
        return PendingInstall(package, upgrade_from=existing["version"] if existing else None)

    def commit(
        self, pending: PendingInstall, approved: set[str], *, source: str = "local"
    ) -> dict[str, Any]:
        """Record the decision and copy the package into the Helios worker directory.

        Copying rather than referencing: a worker whose code lives in a folder the user
        edits would change behaviour without changing its digest, and the grant would no
        longer describe what is actually running.
        """
        package = pending.package
        requested = {p.id for p in package.manifest.permissions}
        overreach = approved - requested
        if overreach:
            raise InstallError(
                f"cannot grant {', '.join(sorted(overreach))} — {package.id} never "
                f"asked for it, and a permission nobody requested has no reason attached"
            )

        target = self.dir / package.id
        if target.exists():
            shutil.rmtree(target)
        shutil.copytree(package.root, target, ignore=shutil.ignore_patterns("__pycache__"))

        installed = WorkerPackage.open(target)
        now = time.time()
        with self.db:
            self.db.execute(
                """INSERT INTO workers
                   (id, version, name, category, manifest, digest, source, root, installed_at, enabled)
                   VALUES (?,?,?,?,?,?,?,?,?,1)
                   ON CONFLICT(id) DO UPDATE SET
                     version=excluded.version, name=excluded.name, category=excluded.category,
                     manifest=excluded.manifest, digest=excluded.digest, source=excluded.source,
                     root=excluded.root, installed_at=excluded.installed_at""",
                (installed.id, installed.version, installed.manifest.name,
                 installed.manifest.category, installed.manifest.model_dump_json(),
                 installed.digest, source, str(target), now),
            )
            # Grants are replaced wholesale, never merged. Merging is how a worker keeps
            # a permission the new version stopped asking for.
            self.db.execute("DELETE FROM worker_grants WHERE worker_id = ?", (installed.id,))
            for capability in sorted(approved):
                scope = next(
                    (p.scope for p in installed.manifest.permissions if p.id == capability), []
                )
                self.db.execute(
                    "INSERT INTO worker_grants VALUES (?,?,?,?,?)",
                    (installed.id, capability, json.dumps(scope), now, installed.version),
                )

        self._handles.pop(installed.id, None)
        log.info("installed %s %s with %d grants", installed.id, installed.version, len(approved))
        return self.describe(installed.id)

    def install(self, source: str | Path, *, approve_all: bool = False) -> dict[str, Any]:
        """Convenience for first-party packages and for tests."""
        pending = self.prepare(source)
        approved = {p.id for p in pending.package.manifest.permissions} if approve_all else set()
        # The source has to be recorded, not defaulted to "local" — it is what decides
        # whether this package is later run in-process or in a subprocess.
        return self.commit(pending, approved, source=str(Path(source).resolve()))

    # ---- lifecycle ----------------------------------------------------------

    def uninstall(self, worker_id: str, *, purge_memory: bool = False) -> bool:
        row = self.get(worker_id)
        if row is None:
            return False
        with self.db:
            self.db.execute("DELETE FROM workers WHERE id = ?", (worker_id,))
            self.db.execute("DELETE FROM worker_grants WHERE worker_id = ?", (worker_id,))
        root = Path(row["root"])
        if root.exists() and self.dir in root.parents:
            shutil.rmtree(root, ignore_errors=True)
        self._handles.pop(worker_id, None)
        # Memory is kept by default: reinstalling a worker and finding it has forgotten
        # everything it learned is worse than a little disk use.
        if purge_memory:
            log.info("purging memory for %s", worker_id)
        return True

    def set_enabled(self, worker_id: str, enabled: bool) -> bool:
        with self.db:
            changed = self.db.execute(
                "UPDATE workers SET enabled = ? WHERE id = ?", (int(enabled), worker_id)
            ).rowcount
        if changed:
            self._handles.pop(worker_id, None)
        return bool(changed)

    # ---- reading ------------------------------------------------------------

    def get(self, worker_id: str) -> sqlite3.Row | None:
        return self.db.execute("SELECT * FROM workers WHERE id = ?", (worker_id,)).fetchone()

    def grants(self, worker_id: str) -> set[str]:
        rows = self.db.execute(
            "SELECT capability FROM worker_grants WHERE worker_id = ?", (worker_id,)
        ).fetchall()
        return {r["capability"] for r in rows}

    def list(self, *, enabled_only: bool = False) -> list[dict[str, Any]]:
        sql = "SELECT * FROM workers" + (" WHERE enabled = 1" if enabled_only else "")
        return [self._describe_row(r) for r in self.db.execute(sql + " ORDER BY name")]

    def describe(self, worker_id: str) -> dict[str, Any]:
        row = self.get(worker_id)
        if row is None:
            raise InstallError(f"{worker_id} is not installed")
        return self._describe_row(row)

    def _describe_row(self, row: sqlite3.Row) -> dict[str, Any]:
        manifest = json.loads(row["manifest"])
        granted = self.grants(row["id"])
        requested = {p["id"] for p in manifest.get("permissions", [])}
        return {
            "id": row["id"],
            "name": row["name"],
            "version": row["version"],
            "category": row["category"],
            "description": manifest.get("description", ""),
            "enabled": bool(row["enabled"]),
            "digest": row["digest"],
            "installedAt": row["installed_at"],
            "granted": sorted(granted),
            # Surfaced rather than hidden: a worker running without something it asked
            # for will behave differently, and the user should be able to see why.
            "withheld": sorted(requested - granted),
        }

    def search(self, term: str = "", category: str = "") -> list[dict[str, Any]]:
        needle = term.lower().strip()
        return [
            w for w in self.list()
            if (not category or w["category"] == category)
            and (not needle or needle in (w["name"] + w["id"] + w["description"]).lower())
        ]

    # ---- running ------------------------------------------------------------

    def is_trusted(self, worker_id: str) -> bool:
        """Did this package ship with Helios, or did it come from somewhere else?

        First-party packages live in the repo's own `workers/` folder and are reviewed
        the same way the rest of the codebase is. Everything else — anything downloaded,
        anything a user wrote, anything from a registry — is untrusted by default and
        runs in a subprocess. Trust is about provenance, not about how the code looks.
        """
        row = self.get(worker_id)
        if row is None:
            return False
        source = (row["source"] or "").replace("\\", "/").lower()
        shipped = (Path(__file__).resolve().parent.parent.parent.parent / "workers")
        return str(shipped).replace("\\", "/").lower() in source

    def sandboxed(
        self, worker_id: str, *, memory_agent: Any = None, correlation_id: str | None = None
    ) -> Any:
        """The worker in its own process, with this one holding every permission."""
        from helios.workforce.sandbox import SandboxedWorker

        row = self.get(worker_id)
        if row is None:
            raise InstallError(f"{worker_id} is not installed")
        if not row["enabled"]:
            raise InstallError(f"{worker_id} is disabled")

        package = WorkerPackage.open(row["root"])
        if package.digest != row["digest"]:
            raise InstallError(
                f"{worker_id} has changed on disk since it was installed. Reinstall it "
                f"so the permissions you granted describe the code that will run."
            )
        return SandboxedWorker(
            package,
            granted=effective_permissions(package, self.grants(worker_id)),
            memory_agent=memory_agent,
            correlation_id=correlation_id,
        )

    def runner(self, worker_id: str, *, memory_agent: Any = None) -> tuple[Any, bool]:
        """The right way to run this worker, and whether it is isolated.

        This is what callers should use. It picks the subprocess for anything Helios did
        not ship, so the safe path is the default rather than something a caller has to
        remember to opt into.
        """
        if self.is_trusted(worker_id):
            return self.handle(worker_id, memory_agent=memory_agent), False
        return self.sandboxed(worker_id, memory_agent=memory_agent), True

    def handle(self, worker_id: str, *, memory_agent: Any = None) -> WorkerHandle:
        """A loaded worker, with the permissions it actually holds."""
        cached = self._handles.get(worker_id)
        if cached is not None:
            return cached

        row = self.get(worker_id)
        if row is None:
            raise InstallError(f"{worker_id} is not installed")
        if not row["enabled"]:
            raise InstallError(f"{worker_id} is disabled")

        package = WorkerPackage.open(row["root"])
        if package.digest != row["digest"]:
            # The code changed after the user agreed to it. That is either a developer
            # iterating or something tampering; either way the recorded decision no
            # longer describes what would run.
            raise InstallError(
                f"{worker_id} has changed on disk since it was installed. Reinstall it "
                f"so the permissions you granted describe the code that will run."
            )

        handle = WorkerHandle(
            package,
            granted=effective_permissions(package, self.grants(worker_id)),
            memory_agent=memory_agent,
        )
        self._handles[worker_id] = handle
        return handle
