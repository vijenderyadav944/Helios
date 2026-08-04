"""Device mesh — pairing, the paired-device registry, and remote capability grants.

Scope, stated plainly: this is the desktop half. It pairs devices, authenticates them,
gates what each may ask for, and routes their requests through the same permission
engine everything else uses. A companion application for the other device is a separate
build; `agents-remote/companion.py` is a reference implementation that speaks the
protocol and can be run on any machine with Python to prove the path end to end.
"""

from helios.mesh.pairing import Pairing, PairingError, PairingSession
from helios.mesh.pairing import pairing as pairing_session
from helios.mesh.registry import DEFAULT_GRANTS, Device, DeviceRegistry
from helios.mesh.registry import registry as device_registry

# Singletons are exported under names that do not collide with the submodules they live
# in — see `test_no_module_shadowing`, which enforces this. Same convention as
# `model_router`, `audit_log`, `skill_registry` and `voice_pipeline`.

__all__ = [
    "DEFAULT_GRANTS",
    "Device",
    "DeviceRegistry",
    "Pairing",
    "PairingError",
    "PairingSession",
    "device_registry",
    "pairing_session",
]
