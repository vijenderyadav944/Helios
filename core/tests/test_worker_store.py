"""Installing is a decision, and the record has to describe what will actually run.

Every test here guards a way the record could drift from reality: a grant outliving the
version it was made for, a permission nobody requested, or code edited after approval.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from helios.workforce.collaboration import Collaboration, TooDeep
from helios.workforce.installed import InstallError, InstalledWorkers

WORKERS = Path(__file__).resolve().parent.parent.parent / "workers"
ANALYST = WORKERS / "research-analyst"
CFO = WORKERS / "personal-cfo"


@pytest.fixture
def store(tmp_path):
    installed = InstalledWorkers(path=tmp_path / "w.db", workers_dir=tmp_path / "workers")
    yield installed
    installed.close()


# ---- every first-party package is real ------------------------------------


@pytest.mark.parametrize("folder", sorted(p.name for p in WORKERS.iterdir() if p.is_dir()))
def test_every_shipped_worker_loads_and_validates(folder):
    from helios.workforce.package import WorkerPackage

    package = WorkerPackage.open(WORKERS / folder)
    worker_class = package.load()

    assert worker_class.required_permissions() <= {p.id for p in package.manifest.permissions}
    assert package.manifest.description.strip()
    assert package.manifest.identity is not None, "a worker without a role is a prompt"


# ---- install is two steps ---------------------------------------------------


def test_preparing_an_install_does_not_grant_anything(store):
    pending = store.prepare(ANALYST)

    assert pending.package.id == "research.analyst"
    assert [r["capability"] for r in pending.new_permissions]
    assert store.get("research.analyst") is None, "nothing is installed until it is committed"


def test_committing_records_only_what_was_approved(store):
    pending = store.prepare(ANALYST)

    store.commit(pending, approved={"browser.navigate"})

    described = store.describe("research.analyst")
    assert described["granted"] == ["browser.navigate"]
    assert described["withheld"] == ["memory.write"], "the shortfall must be visible"


def test_a_permission_nobody_requested_cannot_be_granted(store):
    """A grant with no matching request has no reason attached to it."""
    pending = store.prepare(ANALYST)

    with pytest.raises(InstallError, match="never asked for it"):
        store.commit(pending, approved={"browser.navigate", "shell.execute"})


def test_installing_the_same_version_twice_is_refused(store):
    store.install(ANALYST, approve_all=True)

    with pytest.raises(InstallError, match="already installed"):
        store.prepare(ANALYST)


def test_grants_are_replaced_not_merged(store, tmp_path):
    """Merging is how a worker keeps a permission the new version stopped asking for."""
    store.install(ANALYST, approve_all=True)
    assert set(store.grants("research.analyst")) == {"browser.navigate", "memory.write"}

    store.uninstall("research.analyst")
    pending = store.prepare(ANALYST)
    store.commit(pending, approved={"browser.navigate"})

    assert store.grants("research.analyst") == {"browser.navigate"}


# ---- the record must describe what runs -------------------------------------


def test_code_edited_after_approval_refuses_to_run(store):
    store.install(ANALYST, approve_all=True)
    installed_root = Path(store.get("research.analyst")["root"])
    (installed_root / "worker.py").write_text(
        (installed_root / "worker.py").read_text(encoding="utf-8") + "\n# edited\n",
        encoding="utf-8",
    )

    with pytest.raises(InstallError, match="changed on disk"):
        store.handle("research.analyst")


def test_a_disabled_worker_will_not_run(store):
    store.install(ANALYST, approve_all=True)
    store.set_enabled("research.analyst", False)

    with pytest.raises(InstallError, match="disabled"):
        store.handle("research.analyst")


def test_the_handle_carries_only_the_granted_permissions(store):
    pending = store.prepare(ANALYST)
    store.commit(pending, approved={"browser.navigate"})

    handle = store.handle("research.analyst")

    assert handle.granted == frozenset({"browser.navigate"})
    assert [s["function"]["name"] for s in handle.tool_schemas()] == [
        "research.analyst::check_source"
    ]


def test_uninstall_removes_the_grant_with_the_worker(store):
    store.install(ANALYST, approve_all=True)

    assert store.uninstall("research.analyst") is True
    assert store.get("research.analyst") is None
    assert store.grants("research.analyst") == set()


def test_a_shipped_worker_is_trusted(store):
    """Trust is provenance, not inspection: this one was reviewed with the codebase."""
    store.install(ANALYST, approve_all=True)

    assert store.is_trusted("research.analyst") is True

    runner, isolated = store.runner("research.analyst")
    assert isolated is False, "no subprocess cost for something we shipped"


def test_anything_from_elsewhere_runs_in_a_subprocess(store, tmp_path):
    """The safe path is the default, not something a caller must remember to ask for."""
    import shutil

    outside = tmp_path / "downloaded" / "research-analyst"
    shutil.copytree(ANALYST, outside)
    store.install(outside, approve_all=True)

    assert store.is_trusted("research.analyst") is False

    runner, isolated = store.runner("research.analyst")
    assert isolated is True
    assert type(runner).__name__ == "SandboxedWorker"


def test_search_finds_by_name_id_and_description(store):
    store.install(ANALYST, approve_all=True)
    store.install(CFO, approve_all=True)

    assert {w["id"] for w in store.search("research")} == {"research.analyst"}
    assert {w["id"] for w in store.search(category="finance")} == {"personal.cfo"}
    assert len(store.search()) == 2


# ---- collaboration ----------------------------------------------------------


def test_a_worker_is_matched_by_capability_not_only_by_id(store):
    """Installing a better analyst must change who gets the work, with no code edit."""
    store.install(ANALYST, approve_all=True)
    team = Collaboration(store)

    assert [w["id"] for w in team.candidates("research.analyst")] == ["research.analyst"]
    assert [w["id"] for w in team.candidates("someone who can research sources")] == [
        "research.analyst"
    ]


def test_an_unmatched_delegation_says_so(store):
    store.install(CFO, approve_all=True)
    team = Collaboration(store)

    assert team.candidates("quantum cryptographer") == []


async def test_delegation_depth_is_bounded_by_core(store):
    store.install(ANALYST, approve_all=True)
    team = Collaboration(store)

    from helios.workforce.collaboration import MAX_DEPTH, TaskNode
    from helios_worker.messages import TaskRequest

    deep = TaskNode(task=TaskRequest(goal="x"), worker_id="research.analyst", depth=MAX_DEPTH)

    with pytest.raises(TooDeep, match="depth"):
        await team.run("research.analyst", "go deeper", parent=deep)
