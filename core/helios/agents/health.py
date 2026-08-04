"""Health Agent — real telemetry from this machine.

Everything here is level 0: it observes and never changes anything. The readings drive
the HUD directly. CPU load sets how fast the sun's granulation churns, the health score
sets corona brightness, and each open alert becomes a sunspot on the surface.

Where a reading genuinely is not available (CPU temperature on most Windows machines
without admin rights, for instance) the agent reports `None` rather than inventing a
plausible number. A dashboard that quietly fabricates telemetry is worse than one that
admits a gap.
"""

from __future__ import annotations

import asyncio
import logging
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from typing import Any

import psutil

from helios.agents.base import Agent, AgentSpec, AgentState, BY_ID
from helios.bus import bus
from helios.permissions import ActionRequest, permission_engine as engine

log = logging.getLogger(__name__)

# Thresholds. Warn early enough to act, not so early it becomes noise.
CPU_WARN = 90.0
MEM_WARN = 88.0
DISK_WARN = 90.0
DISK_CRITICAL = 96.0
BATTERY_WARN = 20.0
GPU_TEMP_WARN = 85.0
CPU_TEMP_WARN = 90.0

# CPU has to stay high for this many consecutive readings before it counts as a problem.
# A single spike is normal; a sustained pin is not.
CPU_SUSTAINED_TICKS = 3


@dataclass(slots=True)
class Alert:
    id: str
    severity: str  # info | warn | critical
    title: str
    detail: str
    agent: str = "health"

    def to_json(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "severity": self.severity,
            "title": self.title,
            "detail": self.detail,
            "agent": self.agent,
        }


@dataclass
class HealthAgent(Agent):
    spec: AgentSpec = field(default_factory=lambda: BY_ID["health"])
    interval: float = 2.0

    _cpu_high_streak: int = field(default=0, init=False)
    _last_net: tuple[float, int, int] | None = field(default=None, init=False)
    _last: dict[str, Any] = field(default_factory=dict, init=False)
    _alerts: dict[str, Alert] = field(default_factory=dict, init=False)

    async def on_start(self) -> None:
        psutil.cpu_percent(interval=None)  # prime the counter; first call always reads 0

    @property
    def last_reading(self) -> dict[str, Any]:
        return self._last

    @property
    def alerts(self) -> list[dict[str, Any]]:
        return [a.to_json() for a in self._alerts.values()]

    async def tick(self) -> None:
        async def _read() -> dict[str, Any]:
            return await asyncio.to_thread(self._collect)

        reading = await engine.execute(
            ActionRequest(
                capability="system.telemetry.read",
                actor="health",
                summary="Read system telemetry",
            ),
            _read,
        )

        self._evaluate(reading)
        reading["alerts"] = self.alerts
        reading["score"] = self._score(reading)
        self._last = reading

        if self.state is not AgentState.WORKING:
            await self.set_state(AgentState.IDLE)
        await bus.publish("agent.health.reading", reading, source="health")

    # ---- collection -------------------------------------------------------

    def _collect(self) -> dict[str, Any]:
        now = time.time()

        cpu_percent = psutil.cpu_percent(interval=None)
        freq = psutil.cpu_freq()
        mem = psutil.virtual_memory()
        swap = psutil.swap_memory()

        disks = []
        for part in psutil.disk_partitions(all=False):
            if "cdrom" in part.opts or not part.fstype:
                continue
            try:
                usage = psutil.disk_usage(part.mountpoint)
            except (PermissionError, OSError):
                continue
            disks.append(
                {
                    "mount": part.mountpoint,
                    "device": part.device,
                    "fstype": part.fstype,
                    "percent": usage.percent,
                    "used": usage.used,
                    "free": usage.free,
                    "total": usage.total,
                }
            )

        net = psutil.net_io_counters()
        sent_rate = recv_rate = 0.0
        if self._last_net:
            prev_t, prev_sent, prev_recv = self._last_net
            elapsed = max(now - prev_t, 1e-6)
            sent_rate = max(0.0, (net.bytes_sent - prev_sent) / elapsed)
            recv_rate = max(0.0, (net.bytes_recv - prev_recv) / elapsed)
        self._last_net = (now, net.bytes_sent, net.bytes_recv)

        battery = None
        if hasattr(psutil, "sensors_battery"):
            b = psutil.sensors_battery()
            if b is not None:
                battery = {
                    "percent": round(b.percent, 1),
                    "plugged": bool(b.power_plugged),
                    "secsLeft": (
                        None
                        if b.secsleft in (psutil.POWER_TIME_UNLIMITED, psutil.POWER_TIME_UNKNOWN)
                        else b.secsleft
                    ),
                }

        return {
            "ts": now,
            "cpu": {
                "percent": cpu_percent,
                "cores": psutil.cpu_count(logical=False) or psutil.cpu_count() or 1,
                "threads": psutil.cpu_count() or 1,
                "freqMhz": round(freq.current) if freq else None,
                "perCore": psutil.cpu_percent(interval=None, percpu=True),
            },
            "memory": {
                "percent": mem.percent,
                "used": mem.used,
                "total": mem.total,
                "available": mem.available,
                "swapPercent": swap.percent,
            },
            "disks": disks,
            "network": {
                "sentRate": round(sent_rate),
                "recvRate": round(recv_rate),
                "sentTotal": net.bytes_sent,
                "recvTotal": net.bytes_recv,
            },
            "battery": battery,
            "gpus": self._gpus(),
            "thermal": {"cpuTemp": self._cpu_temp()},
            "processes": len(psutil.pids()),
            "uptime": round(now - psutil.boot_time()),
        }

    def _gpus(self) -> list[dict[str, Any]]:
        """NVIDIA via nvidia-smi. Absent on other vendors — reported as an empty list."""
        if not shutil.which("nvidia-smi"):
            return []
        try:
            out = subprocess.run(
                [
                    "nvidia-smi",
                    "--query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu",
                    "--format=csv,noheader,nounits",
                ],
                capture_output=True,
                text=True,
                timeout=4,
                check=True,
            ).stdout
        except (subprocess.SubprocessError, OSError):
            return []

        gpus = []
        for line in out.strip().splitlines():
            parts = [p.strip() for p in line.split(",")]
            if len(parts) != 5:
                continue
            try:
                used, total = float(parts[2]), float(parts[3])
                gpus.append(
                    {
                        "name": parts[0],
                        "load": float(parts[1]),
                        "memUsedMb": used,
                        "memTotalMb": total,
                        "memPercent": round(used / total * 100, 1) if total else 0.0,
                        "temp": float(parts[4]),
                    }
                )
            except ValueError:
                continue
        return gpus

    def _cpu_temp(self) -> float | None:
        try:
            sensors = psutil.sensors_temperatures()  # type: ignore[attr-defined]
        except (AttributeError, NotImplementedError):
            return None
        for key in ("coretemp", "k10temp", "cpu_thermal", "acpitz"):
            readings = sensors.get(key)
            if readings:
                return round(max(r.current for r in readings), 1)
        for readings in sensors.values():
            if readings:
                return round(max(r.current for r in readings), 1)
        return None

    # ---- evaluation -------------------------------------------------------

    def _evaluate(self, reading: dict[str, Any]) -> None:
        found: dict[str, Alert] = {}

        cpu = reading["cpu"]["percent"]
        self._cpu_high_streak = self._cpu_high_streak + 1 if cpu >= CPU_WARN else 0
        if self._cpu_high_streak >= CPU_SUSTAINED_TICKS:
            found["cpu-sustained"] = Alert(
                "cpu-sustained",
                "warn",
                "CPU pinned",
                f"{cpu:.0f}% for {self._cpu_high_streak * self.interval:.0f}s. "
                f"Something is holding the processor down.",
            )

        mem = reading["memory"]
        if mem["percent"] >= MEM_WARN:
            found["memory-pressure"] = Alert(
                "memory-pressure",
                "warn",
                "Memory pressure",
                f"{mem['percent']:.0f}% of {_gb(mem['total'])} in use, "
                f"{_gb(mem['available'])} free.",
            )

        for disk in reading["disks"]:
            mount = disk["mount"].rstrip("\\/") or disk["mount"]
            if disk["percent"] >= DISK_CRITICAL:
                aid = f"disk-full-{mount}"
                found[aid] = Alert(
                    aid,
                    "critical",
                    f"{mount} is nearly full",
                    f"{disk['percent']:.0f}% used, only {_gb(disk['free'])} left.",
                )
            elif disk["percent"] >= DISK_WARN:
                aid = f"disk-low-{mount}"
                found[aid] = Alert(
                    aid,
                    "warn",
                    f"{mount} is running low",
                    f"{disk['percent']:.0f}% used, {_gb(disk['free'])} left.",
                )

        battery = reading["battery"]
        if battery and not battery["plugged"] and battery["percent"] <= BATTERY_WARN:
            found["battery-low"] = Alert(
                "battery-low",
                "warn",
                "Battery low",
                f"{battery['percent']:.0f}% remaining on battery power.",
            )

        for i, gpu in enumerate(reading["gpus"]):
            if gpu["temp"] >= GPU_TEMP_WARN:
                aid = f"gpu-hot-{i}"
                found[aid] = Alert(
                    aid,
                    "warn",
                    f"{gpu['name']} running hot",
                    f"{gpu['temp']:.0f}°C under {gpu['load']:.0f}% load.",
                )

        cpu_temp = reading["thermal"]["cpuTemp"]
        if cpu_temp is not None and cpu_temp >= CPU_TEMP_WARN:
            found["cpu-hot"] = Alert(
                "cpu-hot", "critical", "CPU running hot", f"{cpu_temp:.0f}°C."
            )

        self._diff_alerts(found)

    def _diff_alerts(self, found: dict[str, Alert]) -> None:
        """Publish only transitions — a sunspot appearing or clearing, not every tick."""
        for aid, alert in found.items():
            if aid not in self._alerts:
                asyncio.create_task(
                    bus.publish("alert.raised", alert.to_json(), source="health")
                )
        for aid in list(self._alerts):
            if aid not in found:
                asyncio.create_task(
                    bus.publish("alert.cleared", {"id": aid}, source="health")
                )
        self._alerts = found

    def _score(self, reading: dict[str, Any]) -> int:
        """0-100 overall health. Drives corona brightness in the HUD."""
        score = 100.0
        score -= max(0.0, reading["cpu"]["percent"] - 70) * 0.35
        score -= max(0.0, reading["memory"]["percent"] - 70) * 0.4

        worst_disk = max((d["percent"] for d in reading["disks"]), default=0.0)
        score -= max(0.0, worst_disk - 75) * 0.8

        for gpu in reading["gpus"]:
            score -= max(0.0, gpu["temp"] - 75) * 0.5

        cpu_temp = reading["thermal"]["cpuTemp"]
        if cpu_temp is not None:
            score -= max(0.0, cpu_temp - 75) * 0.5

        battery = reading["battery"]
        if battery and not battery["plugged"] and battery["percent"] < 25:
            score -= (25 - battery["percent"]) * 0.5

        score -= sum(8 if a.severity == "critical" else 3 for a in self._alerts.values())
        return max(0, min(100, round(score)))


def _gb(value: float) -> str:
    return f"{value / 1_000_000_000:.1f} GB"
