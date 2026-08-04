"""No package may re-export a name that collides with one of its own submodules.

This has bitten five separate times: `helios.providers.router`, `helios.permissions.audit`,
`helios.skills.registry`, `helios.voice.pipeline` and `helios.mesh.registry` each
resolved to a *singleton instance* rather than the module, because the package
`__init__` re-exported an object under the submodule's name.

It fails far from its cause — a baffling `AttributeError` deep in a test — and a written
convention plainly was not enough to stop it recurring. So it is a test.
"""

from __future__ import annotations

import importlib
import pkgutil

import pytest

import helios


def _packages():
    """Every package inside `helios` that has submodules."""
    found = []
    for info in pkgutil.walk_packages(helios.__path__, prefix="helios."):
        if info.ispkg:
            found.append(info.name)
    return ["helios", *found]


@pytest.mark.parametrize("package_name", _packages())
def test_no_module_shadowing(package_name):
    package = importlib.import_module(package_name)
    submodules = {
        info.name for info in pkgutil.iter_modules(package.__path__)
    }

    offenders = []
    for name in submodules:
        exported = getattr(package, name, None)
        if exported is None:
            continue
        # A submodule attribute is fine when it *is* the submodule — that is what
        # `import helios.mesh.registry` legitimately leaves behind.
        if getattr(exported, "__name__", None) == f"{package_name}.{name}":
            continue
        offenders.append(
            f"{package_name}.{name} resolves to {type(exported).__name__}, "
            f"not the module"
        )

    assert not offenders, (
        "package __init__ re-exports something under a submodule's name:\n  "
        + "\n  ".join(offenders)
        + "\n\nRename the export (model_router, audit_log, skill_registry, "
        "voice_pipeline, device_registry) so the module stays reachable."
    )
