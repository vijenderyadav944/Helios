"""Device pairing and what a paired device is allowed to do.

The security properties here matter more than the happy path: a wrong code must not
pair, a revoked device must stop working immediately, and a phone must never be able to
be granted something that could wreck the machine.
"""

from __future__ import annotations

import time

import pytest

from helios.mesh.pairing import MAX_ATTEMPTS, Pairing, PairingError
from helios.mesh.registry import DEFAULT_GRANTS, DeviceRegistry


@pytest.fixture
def registry(tmp_path, monkeypatch):
    reg = DeviceRegistry(tmp_path / "devices.json")
    monkeypatch.setattr("helios.mesh.registry.registry", reg)
    return reg


@pytest.fixture
def pairing():
    return Pairing()


class TestPairing:
    async def test_a_correct_code_pairs(self, pairing, registry):
        session = await pairing.begin()
        device = await pairing.redeem(session.code, name="Pixel", kind="phone")

        assert device.name == "Pixel"
        assert device.token
        assert list(device.grants) == list(DEFAULT_GRANTS)

    async def test_a_wrong_code_does_not(self, pairing, registry):
        await pairing.begin()
        with pytest.raises(PairingError, match="not right"):
            await pairing.redeem("000000", name="Attacker", kind="phone")
        assert registry.active() == []

    async def test_a_code_works_only_once(self, pairing, registry):
        session = await pairing.begin()
        await pairing.redeem(session.code, name="First", kind="phone")

        with pytest.raises(PairingError, match="no pairing is open"):
            await pairing.redeem(session.code, name="Second", kind="phone")
        assert len(registry.active()) == 1

    async def test_guessing_is_limited(self, pairing, registry):
        await pairing.begin()
        for _ in range(MAX_ATTEMPTS - 1):
            with pytest.raises(PairingError):
                await pairing.redeem("111111", name="x", kind="phone")

        with pytest.raises(PairingError, match="too many wrong codes"):
            await pairing.redeem("111111", name="x", kind="phone")

        # The window is closed now, so even the right code is no use.
        assert pairing.session is None

    async def test_codes_expire(self, pairing, registry, monkeypatch):
        session = await pairing.begin()
        monkeypatch.setattr(
            "helios.mesh.pairing.time.time", lambda: session.created + 999
        )
        assert pairing.session is None
        with pytest.raises(PairingError, match="no pairing is open"):
            await pairing.redeem(session.code, name="Late", kind="phone")

    async def test_no_pairing_open_means_no_pairing(self, pairing, registry):
        with pytest.raises(PairingError, match="no pairing is open"):
            await pairing.redeem("123456", name="Uninvited", kind="phone")


class TestDeviceAccess:
    async def _paired(self, pairing, registry):
        session = await pairing.begin()
        return await pairing.redeem(session.code, name="Pixel", kind="phone")

    async def test_a_token_identifies_its_own_device(self, pairing, registry):
        device = await self._paired(pairing, registry)

        assert registry.authenticate(device.token) is device
        assert registry.authenticate("not-a-token") is None
        assert registry.authenticate("") is None

    async def test_default_grants_are_narrow(self, pairing, registry):
        device = await self._paired(pairing, registry)

        assert device.may("system.telemetry.read")
        assert device.may("memory.read")
        # Nothing that changes the machine.
        assert not device.may("file.delete")
        assert not device.may("shell.execute")
        assert not device.may("file.write")

    async def test_grants_match_by_prefix(self, pairing, registry):
        device = await self._paired(pairing, registry)
        registry.grant(device.id, "file.")

        assert device.may("file.read")
        assert device.may("file.search")
        assert not device.may("shell.execute")

    async def test_revoking_takes_effect_at_once(self, pairing, registry):
        device = await self._paired(pairing, registry)
        old_token = device.token

        assert registry.revoke(device.id) is True

        assert registry.authenticate(old_token) is None
        assert not device.may("system.telemetry.read")
        # Kept, not deleted, so the audit trail can still name it.
        assert device.id in registry.devices

    async def test_emergency_disconnect_drops_everything(self, pairing, registry):
        for name in ("Phone", "Tablet", "Laptop"):
            session = await pairing.begin()
            await pairing.redeem(session.code, name=name, kind="phone")
        assert len(registry.active()) == 3

        assert registry.revoke_all() == 3
        assert registry.active() == []

    async def test_devices_survive_a_restart(self, pairing, registry, tmp_path):
        device = await self._paired(pairing, registry)

        reloaded = DeviceRegistry(tmp_path / "devices.json")
        assert reloaded.authenticate(device.token) is not None

    async def test_the_token_is_never_in_the_public_view(self, pairing, registry):
        device = await self._paired(pairing, registry)

        public = device.to_json()
        assert "token" not in public
        assert device.token not in repr(public)
        assert device.token in repr(device.to_json(include_token=True))

    async def test_last_seen_tracks_liveness(self, pairing, registry):
        device = await self._paired(pairing, registry)
        assert device.to_json()["online"] is False

        registry.touch(device, "192.168.1.50")
        assert device.to_json()["online"] is True
        assert device.address == "192.168.1.50"
        assert device.last_seen == pytest.approx(time.time(), abs=5)
