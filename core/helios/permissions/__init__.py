"""The safety spine. Every action any agent takes passes through here."""

from helios.permissions.audit import AuditLog
from helios.permissions.audit import audit as audit_log
from helios.permissions.engine import (
    ActionRequest,
    Decision,
    PermissionDenied,
    PermissionEngine,
)
from helios.permissions.engine import engine as permission_engine
from helios.permissions.levels import CAPABILITIES, Capability, Level

# The singleton is exported as `audit_log`, not `audit`: re-exporting it as `audit`
# would shadow the `helios.permissions.audit` module, so anyone importing the module
# would silently get the instance instead.

__all__ = [
    "CAPABILITIES",
    "ActionRequest",
    "AuditLog",
    "Capability",
    "Decision",
    "Level",
    "PermissionDenied",
    "PermissionEngine",
    "audit_log",
    "permission_engine",
]
