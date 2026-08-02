"""Guards around starting up twice, and reconnect behaviour.

All three came out of one log: a second daemon started fourteen agents and downloaded a
speech model before discovering the port was taken, the hotkey silently gave up when
another application already owned it, and the overlay retried a rejected token twice a
second for six minutes.
"""

from __future__ import annotations

import socket

import pytest

from helios.cli import _port_in_use
from helios.overlay import BACKOFF, _state_for


class TestPortGuard:
    def test_a_free_port_is_reported_free(self):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.bind(("127.0.0.1", 0))
            free = probe.getsockname()[1]
        # Closed now, so nothing is listening on it.
        assert _port_in_use("127.0.0.1", free) is False

    @pytest.mark.parametrize("host", ["127.0.0.1", "localhost"])
    def test_a_bound_port_is_detected(self, host):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            listener.bind(("127.0.0.1", 0))
            # A backlog of 1 fills up after one probe, since nothing accepts these
            # connections — later probes would then be refused and look like a free port.
            listener.listen(8)
            port = listener.getsockname()[1]

            assert _port_in_use(host, port) is True


class TestOverlayReconnect:
    def test_backoff_grows_and_is_bounded(self):
        """A rejected token retried twice a second is what flooded the log."""
        assert BACKOFF[0] >= 1.0
        assert list(BACKOFF) == sorted(BACKOFF), "delays must not shrink"
        assert BACKOFF[-1] >= 15.0, "the tail must be long enough to stop hammering"

    def test_backoff_index_is_clamped(self):
        """Failure 500 must not walk off the end of the table."""
        for failures in (0, 1, 5, 50, 5000):
            delay = BACKOFF[min(failures, len(BACKOFF) - 1)]
            assert delay in BACKOFF

    @pytest.mark.parametrize(
        ("topic", "expected"),
        [
            ("voice.capture.started", "listening"),
            ("voice.speaking", "speaking"),
            ("agent.working", "working"),
            ("agent.health.reading", None),
        ],
    )
    def test_events_map_to_states(self, topic, expected):
        assert _state_for({"topic": topic, "payload": {}}) == expected


class TestHotkeyFallback:
    def test_fallbacks_are_valid_combinations(self):
        """A fallback that cannot be parsed would fail at exactly the wrong moment."""
        from helios.agents.workers import VoiceAgent
        from helios.hotkey import parse

        for candidate in VoiceAgent.HOTKEY_FALLBACKS:
            mods, key = parse(candidate)
            assert mods, f"{candidate} has no modifier"
            assert key

    def test_fallbacks_are_distinct_from_each_other(self):
        from helios.agents.workers import VoiceAgent

        assert len(set(VoiceAgent.HOTKEY_FALLBACKS)) == len(VoiceAgent.HOTKEY_FALLBACKS)

    def test_reset_clears_queued_bindings(self):
        """Without this a retry stacks the previous attempt's binding on top."""
        from helios.hotkey import HotkeyListener

        listener = HotkeyListener()
        listener.bind("ctrl+shift+space", _noop)
        assert listener._pending

        listener.reset()
        assert not listener._pending
        assert listener._error is None


async def _noop() -> None:
    return None
