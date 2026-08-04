"""The skill registry — the only things Helios can actually do.

A skill binds a callable to a registered permission capability. Two rules make this the
safety boundary rather than a convenience layer:

  1. A skill whose `capability` is not in `CAPABILITIES` fails to register. The set of
     things Helios can do is therefore always a subset of what the permission engine
     knows how to gate.
  2. Skills are never invoked directly. `run` wraps every call in `engine.execute`, so
     the level check, the confirmation, the audit record and the undo entry all happen
     whether the caller is the Planner, the API, or a plugin.

The registry doubles as the tool schema handed to the model. The model proposes a skill
name; the registry decides whether that name exists and what it is allowed to do.
"""

from __future__ import annotations

import inspect
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from helios.permissions import ActionRequest, permission_engine as engine
from helios.permissions.levels import CAPABILITIES, Capability

log = logging.getLogger(__name__)

Handler = Callable[..., Awaitable[Any]]
UndoFactory = Callable[[dict[str, Any], Any], Callable[[], Awaitable[None]] | None]

# Which agent a capability belongs to. Longest prefix wins, so `device.notify` can go
# to Communication while the rest of `device.*` stays with Device.
CAPABILITY_OWNER: dict[str, str] = {
    "file.": "file",
    "system.telemetry": "health",
    "system.processes": "health",
    "system.network": "security",
    "memory.": "memory",
    "screen.": "vision",
    "input.": "vision",
    "browser.": "browser",
    "code.": "coding",
    "security.": "security",
    "automation.": "automation",
    "device.notify": "comms",
    "device.": "device",
    "app.": "device",
    "shell.": "coding",
    "process.": "health",
    "voice.": "voice",
    "model.": "orchestrator",
    "audit.": "orchestrator",
}

# Skills whose capability would attribute them to the wrong agent. Reminders are
# created through `automation.create` but belong to Productivity.
SKILL_OWNER: dict[str, str] = {
    "set_reminder": "productivity",
    "list_reminders": "productivity",
    "cancel_reminder": "productivity",
    "ask_user": "orchestrator",
    "recall": "memory",
    "remember": "memory",
    "launch_app": "device",
    "open_in_app": "device",
    # Media transport is keyboard input underneath, but it belongs with the machine
    # and its apps, not with reading the screen.
    "control_media": "device",
    "list_automations": "automation",
}


def owner_of(name: str, capability: str) -> str:
    """Which agent this skill belongs to, for the HUD's agent view."""
    if name in SKILL_OWNER:
        return SKILL_OWNER[name]
    best = ""
    for prefix, agent in CAPABILITY_OWNER.items():
        if capability.startswith(prefix) and len(prefix) > len(best):
            best, owner = prefix, agent
    return owner if best else "orchestrator"


class SkillError(Exception):
    """A skill failed in a way the user should see, phrased for a human."""


@dataclass(frozen=True, slots=True)
class Skill:
    name: str
    capability: str
    description: str
    parameters: dict[str, Any]  # JSON Schema for the arguments
    handler: Handler
    # Builds a summary line for the confirmation prompt from the actual arguments —
    # "Delete C:\reports\old.pdf" beats "Delete a file".
    summarise: Callable[[dict[str, Any]], str]
    undo: UndoFactory | None = None
    required: tuple[str, ...] = ()

    @property
    def spec(self) -> Capability:
        return CAPABILITIES[self.capability]

    @property
    def level(self) -> int:
        return int(self.spec.level)

    def tool_schema(self) -> dict[str, Any]:
        """OpenAI-style function schema, for handing to a model."""
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": f"{self.description} (permission level {self.level})",
                "parameters": {
                    "type": "object",
                    "properties": self.parameters,
                    "required": list(self.required),
                },
            },
        }

    @property
    def agent(self) -> str:
        return owner_of(self.name, self.capability)

    def to_json(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "capability": self.capability,
            "agent": self.agent,
            "description": self.description,
            "level": self.level,
            "levelLabel": self.spec.level.label,
            "reversible": self.spec.reversible,
            "parameters": self.parameters,
            "required": list(self.required),
        }


class SkillRegistry:
    def __init__(self) -> None:
        self._skills: dict[str, Skill] = {}

    def register(self, skill: Skill) -> Skill:
        if skill.capability not in CAPABILITIES:
            # Fail at import time, not at call time. A skill the permission engine
            # cannot gate must never become reachable.
            raise ValueError(
                f"skill '{skill.name}' declares unknown capability '{skill.capability}'"
            )
        if skill.name in self._skills:
            raise ValueError(f"skill '{skill.name}' is already registered")
        self._skills[skill.name] = skill
        return skill

    def get(self, name: str) -> Skill | None:
        return self._skills.get(name)

    def all(self) -> list[Skill]:
        return sorted(self._skills.values(), key=lambda s: (s.level, s.name))

    def within(self, max_level: int) -> list[Skill]:
        return [s for s in self.all() if s.level <= max_level]

    def tool_schemas(self, max_level: int = 4) -> list[dict[str, Any]]:
        return [s.tool_schema() for s in self.within(max_level)]

    async def run(
        self,
        name: str,
        args: dict[str, Any] | None = None,
        *,
        actor: str = "orchestrator",
        correlation_id: str | None = None,
        preapproved_by: str | None = None,
    ) -> Any:
        """Invoke a skill through the permission engine. The only way in."""
        skill = self._skills.get(name)
        if skill is None:
            raise SkillError(f"there is no skill called '{name}'")

        args = dict(args or {})
        missing = [key for key in skill.required if key not in args]
        if missing:
            raise SkillError(
                f"'{name}' needs {', '.join(missing)}"
            )

        # Drop anything the handler does not accept rather than raising TypeError deep
        # inside it — models routinely invent an extra argument.
        accepted = _accepted_kwargs(skill.handler)
        if accepted is not None:
            ignored = set(args) - accepted
            if ignored:
                log.debug("%s: ignoring unexpected arguments %s", name, sorted(ignored))
            args = {k: v for k, v in args.items() if k in accepted}

        result_holder: dict[str, Any] = {}

        async def _call() -> Any:
            value = await skill.handler(**args)
            result_holder["value"] = value
            return value

        request = ActionRequest(
            capability=skill.capability,
            actor=actor,
            summary=skill.summarise(args),
            detail={"skill": name, "args": _redact(args)},
            correlation_id=correlation_id,
            preapproved_by=preapproved_by,
        )

        if skill.undo is not None:
            # The undo closure needs the arguments; the result is only available after
            # the call, so the factory reads it out of the holder at undo time.
            request.undo = _deferred_undo(skill, args, result_holder)

        return await engine.execute(request, _call)


def _deferred_undo(
    skill: Skill, args: dict[str, Any], holder: dict[str, Any]
) -> Callable[[], Awaitable[None]]:
    async def _undo() -> None:
        assert skill.undo is not None
        fn = skill.undo(args, holder.get("value"))
        if fn is not None:
            await fn()

    return _undo


def _accepted_kwargs(handler: Handler) -> set[str] | None:
    try:
        signature = inspect.signature(handler)
    except (TypeError, ValueError):
        return None
    if any(p.kind is inspect.Parameter.VAR_KEYWORD for p in signature.parameters.values()):
        return None
    return set(signature.parameters)


def _redact(args: dict[str, Any]) -> dict[str, Any]:
    """Keep the audit log readable without letting it become a copy of your files."""
    out: dict[str, Any] = {}
    for key, value in args.items():
        if isinstance(value, str) and len(value) > 300:
            out[key] = f"{value[:300]}… ({len(value)} chars)"
        else:
            out[key] = value
    return out


registry = SkillRegistry()


def skill(
    *,
    name: str,
    capability: str,
    description: str,
    parameters: dict[str, Any],
    summarise: Callable[[dict[str, Any]], str],
    required: tuple[str, ...] = (),
    undo: UndoFactory | None = None,
) -> Callable[[Handler], Handler]:
    """Decorator form. Registers on import."""

    def decorate(handler: Handler) -> Handler:
        registry.register(
            Skill(
                name=name,
                capability=capability,
                description=description,
                parameters=parameters,
                handler=handler,
                summarise=summarise,
                required=required,
                undo=undo,
            )
        )
        return handler

    return decorate
