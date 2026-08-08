"""Helios Workforce — installable AI workers.

Expertise lives in packages, not in this codebase. Core supplies memory, permissions,
models, messaging and audit; a worker supplies the knowledge of how to do one job well.

Submodules are imported by name, never re-exported as singletons under the same name —
that collision has cost this project five separate debugging sessions.
"""

from helios.workforce.manifest import API_VERSION, CATEGORIES, Manifest, PermissionRequest

__all__ = ["API_VERSION", "CATEGORIES", "Manifest", "PermissionRequest"]
