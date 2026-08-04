"""Paired devices.

A device earns its own token by completing a pairing handshake, and that token is what
it presents afterwards. Per-device rather than shared, so revoking one phone does not
lock out everything else, and so the audit log can say *which* device asked.

Honest about what this is: **LAN trust with a paired secret**, not zero-trust. The token
is a bearer credential over the local network. Certificate pinning with mTLS is the
right end state and is recorded in the roadmap; until then, do not pair over a network
you would not join.

Grants are per device and per capability prefix. A phone that may read its own
notifications has no business running shell commands, and the default reflects that.
"""

from __future__ import annotations

import json
import logging
import secrets
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from helios.config import data_dir

log = logging.getLogger(__name__)

DEVICES_FILE = data_dir() / "devices.json"

# What a freshly paired device may do. Deliberately narrow: read-only, plus the things
# a companion exists for. Anything more is granted explicitly.
DEFAULT_GRANTS = ("system.telemetry.read", "memory.read", "device.notify")

KINDS = ("phone", "tablet", "laptop", "desktop", "server", "watch", "other")


@dataclass
class Device:
    id: str
    name: str
    kind: str
    token: str
    paired_at: float = field(default_factory=time.time)
    last_seen: float = 0.0
    address: str = ""
    grants: list[str] = field(default_factory=lambda: list(DEFAULT_GRANTS))
    revoked: bool = False

    def may(self, capability: str) -> bool:
        """Prefix match, so a grant of `memory.` covers `memory.read`."""
        if self.revoked:
            return False
        return any(
            capability == grant or capability.startswith(grant.rstrip("*"))
            for grant in self.grants
        )

    def to_json(self, *, include_token: bool = False) -> dict[str, Any]:
        data = asdict(self)
        if not include_token:
            # Never returned over the API. The device holds it; nobody else needs it.
            data.pop("token", None)
        data["pairedAt"] = data.pop("paired_at")
        data["lastSeen"] = data.pop("last_seen")
        data["online"] = time.time() - self.last_seen < 90 if self.last_seen else False
        return data


class DeviceRegistry:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or DEVICES_FILE
        self.devices: dict[str, Device] = {}
        self._load()

    # ---- persistence ------------------------------------------------------

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            log.exception("could not read devices.json; starting with none paired")
            return
        for item in raw:
            try:
                self.devices[item["id"]] = Device(**item)
            except TypeError:
                log.warning("skipping malformed device record: %s", item)

    def _save(self) -> None:
        self.path.write_text(
            json.dumps([asdict(d) for d in self.devices.values()], indent=2),
            encoding="utf-8",
        )

    # ---- pairing ----------------------------------------------------------

    def add(self, *, name: str, kind: str, address: str = "") -> Device:
        if kind not in KINDS:
            kind = "other"
        device = Device(
            id=secrets.token_hex(6),
            name=name.strip()[:60] or "Unnamed device",
            kind=kind,
            token=secrets.token_urlsafe(32),
            address=address,
        )
        self.devices[device.id] = device
        self._save()
        log.info("paired %s (%s) as %s", device.name, device.kind, device.id)
        return device

    def authenticate(self, token: str) -> Device | None:
        if not token:
            return None
        for device in self.devices.values():
            if device.revoked:
                continue
            if secrets.compare_digest(device.token, token):
                return device
        return None

    def touch(self, device: Device, address: str = "") -> None:
        device.last_seen = time.time()
        if address:
            device.address = address
        self._save()

    # ---- management -------------------------------------------------------

    def revoke(self, device_id: str) -> bool:
        """Revoke rather than delete, so the audit trail still names the device."""
        device = self.devices.get(device_id)
        if device is None:
            return False
        device.revoked = True
        device.token = secrets.token_urlsafe(32)  # invalidate immediately
        self._save()
        log.info("revoked device %s (%s)", device.name, device_id)
        return True

    def revoke_all(self) -> int:
        """Emergency disconnect. Every device, at once."""
        count = 0
        for device in self.devices.values():
            if not device.revoked:
                device.revoked = True
                device.token = secrets.token_urlsafe(32)
                count += 1
        self._save()
        if count:
            log.warning("emergency disconnect: revoked %d devices", count)
        return count

    def forget(self, device_id: str) -> bool:
        if self.devices.pop(device_id, None) is None:
            return False
        self._save()
        return True

    def grant(self, device_id: str, capability: str) -> bool:
        device = self.devices.get(device_id)
        if device is None:
            return False
        if capability not in device.grants:
            device.grants.append(capability)
            self._save()
        return True

    def ungrant(self, device_id: str, capability: str) -> bool:
        device = self.devices.get(device_id)
        if device is None or capability not in device.grants:
            return False
        device.grants.remove(capability)
        self._save()
        return True

    def active(self) -> list[Device]:
        return [d for d in self.devices.values() if not d.revoked]

    def snapshot(self) -> list[dict[str, Any]]:
        return [d.to_json() for d in self.devices.values()]


registry = DeviceRegistry()
