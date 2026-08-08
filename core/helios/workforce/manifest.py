"""The worker manifest — what a package declares about itself.

This is the contract that lets expertise arrive as an installed package rather than as
a change to Helios. Everything Core needs to decide *whether to run a worker and what
it may touch* is here, in data, validated before a line of the worker's code is
imported.

Two rules shape the whole schema:

  1. Every permission carries a reason, in the author's words. A prompt that says
     `file.read` teaches people to click Allow; one that says "read Apex classes from
     the local project" is a decision someone can actually make. Publishing a package
     whose permissions lack reasons is refused.

  2. Nothing here is executable. A manifest cannot express "run this at import time".
     Validation happens on inert data, so a malformed or hostile package is rejected
     before it can do anything.
"""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from helios.permissions.levels import CAPABILITIES, Level

API_VERSION = "workforce/v1"

# Reverse-DNS, lowercase. Globally unique because the registry is federated — two
# registries must never disagree about what `salesforce.architect` means.
WORKER_ID = re.compile(r"^[a-z][a-z0-9]*(?:[.-][a-z0-9]+)+$")
SEMVER = re.compile(r"^\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?$")

CATEGORIES = (
    "engineering", "research", "business", "finance",
    "marketing", "salesforce", "productivity", "personal",
)

MemoryAccess = Literal["none", "read", "write"]


class PermissionRequest(BaseModel):
    """One capability a worker asks for, and why it says it needs it."""

    id: str
    reason: str = Field(min_length=12)
    # Narrows a capability that would otherwise be unbounded — hosts for net.fetch,
    # paths for file.read. A scoped grant is the difference between "read files" and
    # "read files in this project".
    scope: list[str] = Field(default_factory=list)

    @field_validator("id")
    @classmethod
    def known_capability(cls, value: str) -> str:
        if value not in CAPABILITIES:
            raise ValueError(
                f"'{value}' is not a capability Helios knows how to gate. "
                f"A worker cannot invent permissions — if it needs something new, the "
                f"capability has to exist in Core first, or there is nothing enforcing it."
            )
        return value

    @field_validator("reason")
    @classmethod
    def a_real_reason(cls, value: str) -> str:
        text = value.strip()
        lazy = {"needed", "required", "for the worker", "to work", "n/a", "because"}
        if text.lower().rstrip(".") in lazy:
            raise ValueError(
                "the reason is shown to the user at install time and has to say what "
                "the worker will actually do with the permission"
            )
        return text

    @property
    def level(self) -> Level:
        return CAPABILITIES[self.id].level


class Identity(BaseModel):
    role: str
    voice: str = ""


class RuntimeSpec(BaseModel):
    sdk: str = ">=1.0,<2.0"
    # module:Class, resolved relative to the package root.
    entrypoint: str

    @field_validator("entrypoint")
    @classmethod
    def looks_like_an_entrypoint(cls, value: str) -> str:
        if ":" not in value or value.count(":") != 1:
            raise ValueError("entrypoint must be 'module.py:ClassName'")
        module, _, symbol = value.partition(":")
        if not module.endswith(".py") or "/" in module or "\\" in module or ".." in module:
            raise ValueError("entrypoint module must be a .py file inside the package")
        if not symbol.isidentifier():
            raise ValueError(f"'{symbol}' is not a valid class name")
        return value


class MemorySpec(BaseModel):
    """Which memory scopes this worker may touch.

    Private defaults to write because a worker with no private memory cannot learn
    anything between tasks. Global defaults to read-only: one worker should not be able
    to rewrite what every other worker believes about the user.
    """

    global_: MemoryAccess = Field(default="read", alias="global")
    project: MemoryAccess = "read"
    private: MemoryAccess = "write"

    model_config = {"populate_by_name": True}


class ModelNeed(BaseModel):
    min_context: int | None = None
    prefers: list[str] = Field(default_factory=list)


class WorkflowStep(BaseModel):
    id: str
    trigger: Literal["manual", "schedule", "event"] = "manual"
    steps: list[str] = Field(default_factory=list)
    schedule: str | None = None


class Dependencies(BaseModel):
    # Other workers this one delegates to. Declared so the store can install them
    # together and so a missing collaborator is caught at install, not mid-task.
    workers: list[str] = Field(default_factory=list)
    services: list[str] = Field(default_factory=list)


class Manifest(BaseModel):
    """A validated worker.yaml."""

    apiVersion: str = API_VERSION
    id: str
    name: str
    version: str
    author: str
    description: str = Field(min_length=16)
    category: str
    license: str = "Apache-2.0"
    homepage: str | None = None

    runtime: RuntimeSpec
    identity: Identity | None = None
    goals: list[str] = Field(default_factory=list)
    permissions: list[PermissionRequest] = Field(default_factory=list)
    memory: MemorySpec = Field(default_factory=MemorySpec)
    models: dict[str, ModelNeed] = Field(default_factory=dict)
    skills: list[str] = Field(default_factory=list)
    tools: list[str] = Field(default_factory=list)
    dependencies: Dependencies = Field(default_factory=Dependencies)
    workflows: list[WorkflowStep] = Field(default_factory=list)
    ui: dict[str, list[str]] = Field(default_factory=dict)

    @field_validator("apiVersion")
    @classmethod
    def supported_api(cls, value: str) -> str:
        if value != API_VERSION:
            raise ValueError(
                f"this Helios speaks {API_VERSION}; the package declares {value!r}"
            )
        return value

    @field_validator("id")
    @classmethod
    def valid_id(cls, value: str) -> str:
        if not WORKER_ID.match(value):
            raise ValueError(
                f"'{value}' is not a valid worker id — use reverse-DNS style, "
                f"lowercase, at least two segments, e.g. 'salesforce.architect'"
            )
        return value

    @field_validator("version")
    @classmethod
    def valid_version(cls, value: str) -> str:
        if not SEMVER.match(value):
            raise ValueError(f"'{value}' is not a semantic version")
        return value

    @field_validator("category")
    @classmethod
    def known_category(cls, value: str) -> str:
        if value not in CATEGORIES:
            raise ValueError(
                f"'{value}' is not a category — one of {', '.join(CATEGORIES)}"
            )
        return value

    @model_validator(mode="after")
    def coherent(self) -> Manifest:
        duplicates = {p.id for p in self.permissions if
                      sum(1 for q in self.permissions if q.id == p.id) > 1}
        if duplicates:
            raise ValueError(f"permission requested twice: {', '.join(sorted(duplicates))}")

        # A worker asking for level 4 is asking to format disks or change credentials.
        # No expertise package has a legitimate need for that, and allowing it would
        # mean one bad install could do unbounded damage.
        critical = [p.id for p in self.permissions if p.level >= Level.CRITICAL]
        if critical:
            raise ValueError(
                f"workers cannot request level 4 capabilities ({', '.join(critical)}). "
                f"Those stay with the user and the built-in agents."
            )

        if self.dependencies.workers and self.id in self.dependencies.workers:
            raise ValueError("a worker cannot depend on itself")
        return self

    # ---- what Core asks a manifest -------------------------------------------

    @property
    def max_level(self) -> int:
        return max((int(p.level) for p in self.permissions), default=0)

    @property
    def needs_review(self) -> bool:
        """Anything above level 1 is a decision the user should see, not a default."""
        return self.max_level >= int(Level.MEDIUM)

    def review(self) -> list[dict[str, Any]]:
        """The install prompt, in the order a person should read it: riskiest first."""
        return [
            {
                "capability": p.id,
                "level": int(p.level),
                "levelLabel": p.level.label,
                "reason": p.reason,
                "scope": p.scope,
                "reversible": CAPABILITIES[p.id].reversible,
            }
            for p in sorted(self.permissions, key=lambda p: -int(p.level))
        ]

    def summary(self) -> str:
        role = self.identity.role if self.identity else self.category
        return f"{self.name} {self.version} — {role}"
