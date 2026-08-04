"""The pairing handshake.

Trust is established the only way that needs no accounts and no third party: a short
code the user reads off one screen and types into the other. Physical presence is the
authentication.

The code is deliberately awkward to attack rather than awkward to type — six digits,
one at a time, valid for two minutes, and burned on first use or third wrong guess. A
long-lived code sitting on screen would be the weak point, so it is short-lived instead
of long.
"""

from __future__ import annotations

import logging
import secrets
import time
from dataclasses import dataclass, field
from typing import Any

from helios.bus import bus

log = logging.getLogger(__name__)

CODE_LIFETIME = 120.0  # seconds — long enough to walk to the other device
MAX_ATTEMPTS = 3


@dataclass
class PairingSession:
    code: str
    created: float = field(default_factory=time.time)
    attempts: int = 0
    used: bool = False

    @property
    def expired(self) -> bool:
        return time.time() - self.created > CODE_LIFETIME

    @property
    def live(self) -> bool:
        return not self.used and not self.expired and self.attempts < MAX_ATTEMPTS

    @property
    def seconds_left(self) -> int:
        return max(0, int(CODE_LIFETIME - (time.time() - self.created)))

    def to_json(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "secondsLeft": self.seconds_left,
            "attemptsLeft": max(0, MAX_ATTEMPTS - self.attempts),
        }


class PairingError(Exception):
    pass


class Pairing:
    """One pairing window at a time. Two open codes would double the guess surface."""

    def __init__(self) -> None:
        self._session: PairingSession | None = None

    @property
    def session(self) -> PairingSession | None:
        if self._session and not self._session.live:
            return None
        return self._session

    async def begin(self) -> PairingSession:
        # `secrets` rather than `random`: this is a credential, however short-lived.
        code = f"{secrets.randbelow(1_000_000):06d}"
        self._session = PairingSession(code=code)
        await bus.publish("mesh.pairing.open", self._session.to_json(), source="device")
        log.info("pairing open for %.0fs", CODE_LIFETIME)
        return self._session

    async def cancel(self) -> None:
        self._session = None
        await bus.publish("mesh.pairing.closed", {}, source="device")

    async def redeem(self, code: str, *, name: str, kind: str, address: str = ""):
        """Exchange a correct code for a device token. One shot per code."""
        from helios.mesh.registry import registry

        session = self.session
        if session is None:
            raise PairingError(
                "no pairing is open — start one in Settings, or run `helios devices pair`"
            )

        session.attempts += 1
        if not secrets.compare_digest(session.code, (code or "").strip()):
            left = max(0, MAX_ATTEMPTS - session.attempts)
            await bus.publish(
                "mesh.pairing.failed", {"attemptsLeft": left}, source="device"
            )
            if left == 0:
                self._session = None
                raise PairingError("too many wrong codes — pairing closed. Start again.")
            raise PairingError(f"that code is not right. {left} attempts left.")

        session.used = True
        self._session = None

        device = registry.add(name=name, kind=kind, address=address)
        await bus.publish(
            "mesh.paired",
            {"id": device.id, "name": device.name, "kind": device.kind},
            source="device",
        )
        return device


pairing = Pairing()
