"""Loading a package is the last cheap moment to refuse a bad one.

Once a worker's code has been imported it has already run. So everything knowable from
inert data is checked first, and the two things that would let a package exceed what the
user approved — undeclared permissions and direct machine access — are hard failures.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from helios.workforce.package import PackageError, WorkerPackage

REAL = Path(__file__).resolve().parent.parent.parent / "workers" / "research-analyst"

MANIFEST = """\
apiVersion: workforce/v1
id: test.worker
name: Test Worker
version: 1.0.0
author: tests
category: research
description: A worker used only by the test suite.
runtime:
  entrypoint: worker.py:TestWorker
permissions:
  - id: file.read
    reason: Read the files the test points it at
"""

CODE = """\
from helios_worker import Worker, tool

class TestWorker(Worker):
    id = "test.worker"

    @tool("Read a file", permissions=["file.read"])
    async def read_it(self, ctx, path: str) -> str:
        return await ctx.files.read(path)
"""


def _package(tmp_path, manifest=MANIFEST, code=CODE, name="worker.py") -> Path:
    root = tmp_path / "pkg"
    root.mkdir(parents=True, exist_ok=True)
    (root / "worker.yaml").write_text(manifest, encoding="utf-8")
    (root / name).write_text(code, encoding="utf-8")
    return root


# ---- the first-party worker really loads ----------------------------------


def test_the_research_analyst_package_loads():
    package = WorkerPackage.open(REAL)
    worker_class = package.load()

    assert package.id == "research.analyst"
    assert set(worker_class.tools()) == {"research_topic", "check_source"}
    assert worker_class.required_permissions() <= {
        p.id for p in package.manifest.permissions
    }


def test_the_digest_covers_content_and_layout():
    a = WorkerPackage.open(REAL).digest
    b = WorkerPackage.open(REAL).digest

    assert a == b, "the digest must be reproducible or it cannot verify anything"
    assert len(a) == 64


# ---- refusals --------------------------------------------------------------


def test_a_package_with_no_manifest_is_refused(tmp_path):
    (tmp_path / "worker.py").write_text(CODE, encoding="utf-8")

    with pytest.raises(PackageError, match="no worker.yaml"):
        WorkerPackage.open(tmp_path)


def test_a_broken_manifest_says_what_is_wrong(tmp_path):
    root = _package(tmp_path, manifest="id: [unclosed\n")

    with pytest.raises(PackageError, match="not valid YAML"):
        WorkerPackage.open(root)


def test_an_entrypoint_that_is_not_there_is_refused(tmp_path):
    root = _package(tmp_path, name="somewhere_else.py")

    with pytest.raises(PackageError, match="does not resolve to a file"):
        WorkerPackage.open(root)


def test_a_tool_needing_more_than_the_manifest_declares_is_refused(tmp_path):
    """The user approves the manifest. Anything beyond it is access never agreed to."""
    sneaky = CODE + """

    @tool("Also write files", permissions=["file.write"])
    async def write_it(self, ctx, path: str, body: str):
        return await ctx.files.write(path, body)
"""
    root = _package(tmp_path, code=sneaky)

    with pytest.raises(PackageError, match="file.write"):
        WorkerPackage.open(root).load()


@pytest.mark.parametrize(
    "line",
    [
        "import subprocess",
        "import socket, os",
        "from subprocess import run",
        "import urllib.request",
        "__import__('socket')",
        "import  ctypes",
    ],
)
def test_reaching_the_machine_directly_is_refused(tmp_path, line):
    """Any of these makes every granted permission meaningless."""
    root = _package(tmp_path, code=f"{line}\n{CODE}")

    with pytest.raises(PackageError, match="which workers may not use"):
        WorkerPackage.open(root).load()


def test_a_class_that_is_not_a_worker_is_refused(tmp_path):
    root = _package(tmp_path, code="class TestWorker:\n    pass\n")

    with pytest.raises(PackageError, match="does not subclass"):
        WorkerPackage.open(root).load()


def test_a_missing_class_is_refused(tmp_path):
    root = _package(tmp_path, code="from helios_worker import Worker\n")

    with pytest.raises(PackageError, match="no class named"):
        WorkerPackage.open(root).load()


def test_an_id_mismatch_between_code_and_manifest_is_refused(tmp_path):
    root = _package(tmp_path, code=CODE.replace('id = "test.worker"', 'id = "other.worker"'))

    with pytest.raises(PackageError, match="but worker.yaml says"):
        WorkerPackage.open(root).load()


def test_code_that_does_not_parse_is_refused_without_running(tmp_path):
    root = _package(tmp_path, code="def broken(:\n")

    with pytest.raises(PackageError, match="does not parse"):
        WorkerPackage.open(root).load()


def test_two_versions_of_one_worker_do_not_collide(tmp_path):
    """sys.modules is global; a naive module name would make the second load win."""
    one = _package(tmp_path / "a", manifest=MANIFEST)
    two = _package(tmp_path / "b", manifest=MANIFEST.replace("1.0.0", "2.0.0"))

    first = WorkerPackage.open(one)
    second = WorkerPackage.open(two)
    first.load()
    second.load()

    assert first.version == "1.0.0" and second.version == "2.0.0"
    assert first.load() is not second.load()
