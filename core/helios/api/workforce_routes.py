"""HTTP surface for Workforce.

Install stays two calls — `prepare` returns the review, `commit` records the decision.
Collapsing them into one would make the permission review decoration: a single endpoint
that both shows the permissions and grants them is not a decision, it is a notification.
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from helios.workforce.installed import InstallError, InstalledWorkers

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["workforce"])

_store: InstalledWorkers | None = None
# Pending installs live only until decided. Keyed by worker id, so a second prepare for
# the same worker replaces the first rather than leaving a stale review to approve.
_pending: dict[str, Any] = {}


def store() -> InstalledWorkers:
    global _store
    if _store is None:
        _store = InstalledWorkers()
    return _store


class PrepareBody(BaseModel):
    source: str


class GrantBody(BaseModel):
    approved: list[str] = []


@router.get("/workers")
async def list_workers(all: bool = False) -> dict[str, Any]:
    return {"workers": store().list(enabled_only=not all)}


@router.get("/workers/{worker_id}")
async def worker_info(worker_id: str) -> dict[str, Any]:
    try:
        return store().describe(worker_id)
    except InstallError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.post("/workers/prepare")
async def prepare_install(body: PrepareBody) -> dict[str, Any]:
    """Validate a package and return what the user is being asked to agree to."""
    try:
        pending = store().prepare(body.source)
    except InstallError as exc:
        raise HTTPException(400, str(exc)) from exc
    _pending[pending.package.id] = pending
    return pending.to_json()


@router.post("/workers/{worker_id}/install")
async def commit_install(worker_id: str, body: GrantBody) -> dict[str, Any]:
    """Record the decision. Only capabilities the package asked for can be granted."""
    pending = _pending.get(worker_id)
    if pending is None:
        raise HTTPException(
            409, f"no review is open for {worker_id} — call /api/workers/prepare first"
        )
    try:
        result = store().commit(pending, set(body.approved))
    except InstallError as exc:
        raise HTTPException(400, str(exc)) from exc
    _pending.pop(worker_id, None)
    return result


@router.delete("/workers/{worker_id}")
async def uninstall(worker_id: str, purge: bool = False) -> dict[str, Any]:
    if not store().uninstall(worker_id, purge_memory=purge):
        raise HTTPException(404, f"{worker_id} is not installed")
    return {"ok": True, "memoryKept": not purge}


@router.post("/workers/{worker_id}/enabled")
async def set_enabled(worker_id: str, enabled: bool = True) -> dict[str, Any]:
    if not store().set_enabled(worker_id, enabled):
        raise HTTPException(404, f"{worker_id} is not installed")
    return store().describe(worker_id)


@router.get("/store/search")
async def search(q: str = "", category: str = "") -> dict[str, Any]:
    """Installed workers only. Use /api/store/available to browse what can be added."""
    return {"workers": store().search(q, category), "sources": ["local"]}


@router.get("/store/available")
async def store_available(q: str = "", category: str = "") -> dict[str, Any]:
    """Everything installable, with what each one is asking for and why.

    The permissions travel with the listing so the browse view can show them before the
    user commits to anything — the decision is the point of this screen, not the
    download.
    """
    from helios.workforce.catalog import available, categories, sources

    installed = {row["id"] for row in store().list(enabled_only=False)}
    listings = available(installed)

    needle = q.lower().strip()
    shown = [
        listing for listing in listings
        if (not category or listing["category"] == category)
        and (
            not needle
            or needle in f"{listing['name']} {listing['id']} {listing['description']} "
            f"{' '.join(listing['skills'])}".lower()
        )
    ]
    return {
        "workers": shown,
        "categories": categories(listings),
        "total": len(listings),
        "sources": [str(path) for path in sources()],
    }


class TaskBody(BaseModel):
    goal: str
    worker: str = ""


@router.post("/workers/tasks")
async def run_task(body: TaskBody) -> dict[str, Any]:
    """Hand a goal to a worker, or to whoever matches it."""
    from helios.orchestrator import orchestrator
    from helios.workforce.collaboration import Collaboration

    memory = orchestrator.agents.get("memory")
    team = Collaboration(store(), memory_agent=memory)
    want = body.worker or body.goal

    if not team.candidates(want):
        raise HTTPException(
            404,
            f"no installed worker matches that. Installed: "
            f"{', '.join(w['id'] for w in store().list()) or 'none'}",
        )
    try:
        outcome = await team.run(want, body.goal)
    except Exception as exc:
        log.exception("worker task failed")
        raise HTTPException(500, str(exc)) from exc

    return {
        "summary": getattr(outcome, "summary", str(outcome)),
        "data": getattr(outcome, "data", {}),
        "sources": getattr(outcome, "sources", []),
        "confident": getattr(outcome, "confident", True),
        "tree": team.tree(),
    }
