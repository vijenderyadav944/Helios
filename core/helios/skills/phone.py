"""Doing things on a paired phone.

Helios does not reach into the phone. It asks, and the companion app on the phone
decides whether that is something it offers. Two consequences worth being explicit
about, because they are the difference between a useful feature and a liability:

  * **Nothing is typed on your behalf.** No passwords, no PINs, no unlock. A credential
    Helios can replay is one anyone reaching Helios can replay, and the audit log would
    record its use without recording the authority for it. Asked for directly and
    declined; recorded in ROADMAP.md as not planned.
  * **The phone is the final gate.** Even a granted action can be refused there. The
    companion app is on the device the user is holding, so it gets the last word.
"""

from __future__ import annotations

import logging
from typing import Any

from helios.skills.registry import SkillError, skill

log = logging.getLogger(__name__)


def _devices() -> Any:
    from helios.mesh import device_registry as registry

    return registry


def _resolve(name: str = "") -> Any:
    """Find the device to talk to, or say plainly why we cannot."""
    registry = _devices()
    live = [d for d in registry.all() if not d.revoked]
    if not live:
        raise SkillError(
            "no phone is paired. Run `helios devices pair` on this machine and enter "
            "the code in the Helios companion app."
        )
    if not name:
        if len(live) > 1:
            names = ", ".join(d.name for d in live)
            raise SkillError(f"several devices are paired ({names}) — say which one")
        return live[0]

    needle = name.strip().lower()
    for device in live:
        if needle in device.name.lower() or needle == device.id:
            return device
    raise SkillError(
        f"no paired device matches '{name}'. Paired: {', '.join(d.name for d in live)}"
    )


@skill(
    name="phone_action",
    capability="device.notify",
    description=(
        "Do something on a paired phone — send a notification, read the battery, copy "
        "to its clipboard, speak aloud on it. The phone advertises what it can do; "
        "use `phone_capabilities` first if you are unsure what is available."
    ),
    parameters={
        "action": {
            "type": "string",
            "description": "What to do, e.g. notify, battery, clipboard.set, speak, vibrate",
        },
        "args": {"type": "object", "description": "Arguments for that action"},
        "device": {"type": "string", "description": "Which phone, if several are paired"},
    },
    required=("action",),
    summarise=lambda a: f"Ask the phone to {a.get('action')}",
)
async def phone_action(action: str, args: dict[str, Any] | None = None, device: str = "") -> dict:
    from helios.mesh.jobs import MeshJobError, jobs

    target = _resolve(device)
    try:
        result = await jobs.ask(target.id, action.strip(), args or {})
    except MeshJobError as exc:
        raise SkillError(str(exc)) from exc
    return {"device": target.name, "action": action, "result": result}


@skill(
    name="phone_capabilities",
    capability="device.read",
    description=(
        "List the paired phones and what each one can actually do. A phone only offers "
        "what its companion app supports, so this is the truth rather than a guess."
    ),
    parameters={},
    summarise=lambda _: "List paired phones and what they can do",
)
async def phone_capabilities() -> dict:
    from helios.mesh.jobs import jobs

    registry = _devices()
    devices = []
    for device in registry.all():
        if device.revoked:
            continue
        offers = jobs.offers(device.id)
        devices.append({
            "name": device.name,
            "id": device.id,
            "kind": device.kind,
            # Empty means the companion has not connected since Helios started — the
            # device is paired but not currently reachable, which is a different thing
            # from a device that can do nothing.
            "canDo": offers,
            "connected": bool(offers),
            "grants": device.grants,
            "queued": jobs.pending(device.id),
        })
    return {"devices": devices, "count": len(devices)}
