"""Loading a worker package.

The load is where a directory of someone else's code becomes something Helios will run,
so it is the last point at which a bad package can be refused cheaply. Four checks, in
this order, each cheaper than the one after:

  1. the manifest parses and validates          (inert data)
  2. the package layout is what it claims        (stat calls)
  3. the entrypoint resolves inside the package  (path arithmetic, no import)
  4. the code's tools match the manifest         (import — the first risky step)

Importing is deliberately last. Everything that can be known without executing the
package's code is established first.
"""

from __future__ import annotations

import hashlib
import importlib.util
import logging
import sys
from pathlib import Path
from typing import Any

import yaml

from helios.workforce.manifest import Manifest

log = logging.getLogger(__name__)

MANIFEST_NAME = "worker.yaml"
# Everything the SDK ships. A worker importing outside this list is reaching for the
# machine directly, which is what the permission system exists to prevent.
BLOCKED_IMPORTS = {
    "subprocess", "socket", "ctypes", "multiprocessing", "shutil",
    "urllib", "urllib3", "requests", "httpx", "aiohttp", "ftplib", "telnetlib",
    "pty", "posix", "winreg", "pickle", "marshal",
}


class PackageError(Exception):
    """A package cannot be loaded, phrased for whoever has to fix it."""


class WorkerPackage:
    """A validated, loadable worker package on disk."""

    def __init__(self, root: Path, manifest: Manifest, digest: str) -> None:
        self.root = root
        self.manifest = manifest
        self.digest = digest
        self._class: type | None = None

    @property
    def id(self) -> str:
        return self.manifest.id

    @property
    def version(self) -> str:
        return self.manifest.version

    # ---- loading -----------------------------------------------------------

    @classmethod
    def open(cls, root: str | Path) -> WorkerPackage:
        root = Path(root).resolve()
        if not root.is_dir():
            raise PackageError(f"{root} is not a directory")

        manifest_path = root / MANIFEST_NAME
        if not manifest_path.exists():
            raise PackageError(
                f"no {MANIFEST_NAME} in {root.name} — every worker package needs one, "
                f"it is how Helios knows what the package may do"
            )

        try:
            raw = yaml.safe_load(manifest_path.read_text(encoding="utf-8-sig"))
        except yaml.YAMLError as exc:
            raise PackageError(f"{MANIFEST_NAME} is not valid YAML: {exc}") from exc
        if not isinstance(raw, dict):
            raise PackageError(f"{MANIFEST_NAME} must be a mapping, not {type(raw).__name__}")

        try:
            manifest = Manifest(**raw)
        except Exception as exc:
            raise PackageError(f"{MANIFEST_NAME} is not valid:\n{exc}") from exc

        module_name = manifest.runtime.entrypoint.split(":")[0]
        entry = (root / module_name).resolve()
        # The manifest validator already rejects '..' and separators; this is the
        # belt-and-braces check against a symlink pointing out of the package.
        if not entry.is_file() or root not in entry.parents:
            raise PackageError(
                f"entrypoint '{module_name}' does not resolve to a file inside the package"
            )

        return cls(root, manifest, _digest(root))

    def load(self) -> type:
        """Import the worker class. The first point at which the package's code runs."""
        if self._class is not None:
            return self._class

        module_name, _, symbol = self.manifest.runtime.entrypoint.partition(":")
        path = self.root / module_name

        source = path.read_text(encoding="utf-8")
        offenders = _blocked_imports(source)
        if offenders:
            raise PackageError(
                f"{self.id} imports {', '.join(sorted(offenders))}, which workers may "
                f"not use — reach the machine through `ctx` so the permissions the user "
                f"granted actually apply"
            )

        # A unique module name per worker and version, so two versions of the same
        # worker never collide in sys.modules.
        internal = f"helios_workers.{self.id.replace('.', '_')}_{self.version.replace('.', '_')}"
        spec = importlib.util.spec_from_file_location(internal, path)
        if spec is None or spec.loader is None:
            raise PackageError(f"could not load {path}")

        module = importlib.util.module_from_spec(spec)
        sys.modules[internal] = module
        try:
            spec.loader.exec_module(module)
        except Exception as exc:
            sys.modules.pop(internal, None)
            raise PackageError(f"{self.id} failed while loading: {exc}") from exc

        worker_class = getattr(module, symbol, None)
        if worker_class is None:
            raise PackageError(f"{module_name} has no class named '{symbol}'")

        self._verify(worker_class)
        self._class = worker_class
        return worker_class

    def _verify(self, worker_class: type) -> None:
        """The code and the manifest must agree.

        Caught here rather than at call time: a package whose tools need more than the
        manifest admits would otherwise fail halfway through someone's task, after the
        user had already approved a narrower-looking list.
        """
        from helios_worker import Worker

        if not (isinstance(worker_class, type) and issubclass(worker_class, Worker)):
            raise PackageError(
                f"'{worker_class.__name__}' does not subclass helios_worker.Worker"
            )

        declared = {p.id for p in self.manifest.permissions}
        needed = worker_class.required_permissions()
        undeclared = needed - declared
        if undeclared:
            raise PackageError(
                f"{self.id} has tools needing {', '.join(sorted(undeclared))}, which "
                f"{MANIFEST_NAME} does not declare. The user approves the manifest, so "
                f"anything not in it would be access they never agreed to."
            )

        if worker_class.id and worker_class.id != self.manifest.id:
            raise PackageError(
                f"the class says id={worker_class.id!r} but {MANIFEST_NAME} says "
                f"{self.manifest.id!r}"
            )

        tools = set(worker_class.tools())
        promised = set(self.manifest.tools)
        missing = promised - tools
        if missing:
            log.warning(
                "%s lists tools in its manifest that the code does not define: %s",
                self.id, ", ".join(sorted(missing)),
            )

    def to_json(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.manifest.name,
            "version": self.version,
            "category": self.manifest.category,
            "description": self.manifest.description,
            "digest": self.digest,
            "permissions": self.manifest.review(),
            "needsReview": self.manifest.needs_review,
            "root": str(self.root),
        }


def _blocked_imports(source: str) -> set[str]:
    """Find blocked imports without executing anything.

    An AST walk, not a regex: `import  socket` with two spaces, or `from socket import
    *`, are the same thing to Python and should be the same thing here.
    """
    import ast

    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        raise PackageError(f"the worker's code does not parse: {exc}") from exc

    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                if root in BLOCKED_IMPORTS:
                    found.add(root)
        elif isinstance(node, ast.ImportFrom):
            root = (node.module or "").split(".")[0]
            if root in BLOCKED_IMPORTS:
                found.add(root)
        # __import__("socket") sidesteps both of the above.
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if node.func.id == "__import__" and node.args:
                first = node.args[0]
                if isinstance(first, ast.Constant) and isinstance(first.value, str):
                    if first.value.split(".")[0] in BLOCKED_IMPORTS:
                        found.add(first.value.split(".")[0])
    return found


def _digest(root: Path) -> str:
    """Content hash of the package, for integrity and for spotting local edits.

    Sorted so it is reproducible, and it covers paths as well as bytes — moving a file
    changes the package even when no byte does.
    """
    sha = hashlib.sha256()
    for path in sorted(p for p in root.rglob("*") if p.is_file()):
        if "__pycache__" in path.parts:
            continue
        sha.update(str(path.relative_to(root)).replace("\\", "/").encode())
        sha.update(path.read_bytes())
    return sha.hexdigest()
