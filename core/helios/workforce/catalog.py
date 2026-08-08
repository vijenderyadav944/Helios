"""What is available to install.

A registry is a place packages come from. Today that is one or more directories on this
machine; tomorrow it is an HTTP index. The shape of what this returns is the same either
way, so the UI that browses it does not change when a remote registry appears — which is
why this returns listings rather than file paths.

Nothing here loads or executes a package. Browsing a store must never run code from it;
the manifest is inert data and that is all a listing needs.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import yaml

from helios.config import data_dir
from helios.workforce.manifest import Manifest

log = logging.getLogger(__name__)


def sources() -> list[Path]:
    """Where to look for installable packages.

    The repo's own `workers/` folder, plus anything the user drops in their Helios data
    directory. Both are local; a remote index joins this list later.
    """
    found: list[Path] = []
    # core/helios/workforce/catalog.py -> workforce -> helios -> core -> repo
    repo = Path(__file__).resolve().parent.parent.parent.parent
    for candidate in (repo / "workers", data_dir() / "available"):
        if candidate.is_dir():
            found.append(candidate)
    return found


def _listing(root: Path) -> dict[str, Any] | None:
    """Read one package's manifest. Returns None rather than raising: one malformed
    package in a folder must not stop the rest of the shelf being browsable."""
    manifest_path = root / "worker.yaml"
    if not manifest_path.exists():
        return None
    try:
        raw = yaml.safe_load(manifest_path.read_text(encoding="utf-8-sig"))
        manifest = Manifest(**raw)
    except Exception as exc:
        log.info("skipping %s — its manifest is not valid: %s", root.name, exc)
        return None

    return {
        "id": manifest.id,
        "name": manifest.name,
        "version": manifest.version,
        "author": manifest.author,
        "category": manifest.category,
        "description": manifest.description.strip(),
        "role": manifest.identity.role if manifest.identity else "",
        "skills": manifest.skills,
        "permissions": manifest.review(),
        "needsReview": manifest.needs_review,
        "source": str(root),
    }


def available(installed_ids: set[str] | None = None) -> list[dict[str, Any]]:
    """Everything installable, newest-looking first, with what is already installed
    marked rather than hidden — seeing that you have it is more useful than wondering
    why it is missing."""
    installed_ids = installed_ids or set()
    listings: dict[str, dict[str, Any]] = {}

    for root in sources():
        for child in sorted(root.iterdir()):
            if not child.is_dir():
                continue
            listing = _listing(child)
            if listing is None:
                continue
            listing["installed"] = listing["id"] in installed_ids
            # Later sources win, so a user's own copy overrides the shipped one.
            listings[listing["id"]] = listing

    return sorted(listings.values(), key=lambda w: (w["installed"], w["category"], w["name"]))


def categories(listings: list[dict[str, Any]]) -> list[str]:
    return sorted({listing["category"] for listing in listings})
