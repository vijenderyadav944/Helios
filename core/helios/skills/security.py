"""Security skills — posture, not detection.

Deliberately scoped: this reads what your defences are set to and what is configured to
run, and reports it. It is not an EDR and does not claim to detect malware. Behavioural
detection is a specialist domain with a brutal false-positive problem, and shipping a
heuristic labelled "malware detection" would be worse than shipping nothing.

Everything here is level 0 — read only. Nothing in this module changes a setting, and
nothing quarantines or deletes.
"""

from __future__ import annotations

import asyncio
import json
import logging
import shutil
import sys
from typing import Any

import psutil

from helios.skills.registry import SkillError, skill

log = logging.getLogger(__name__)

PS_TIMEOUT = 25

# Ports worth mentioning when something is listening on all interfaces rather than
# loopback — these are the ones that carry real risk when exposed.
NOTABLE_PORTS = {
    22: "SSH",
    23: "Telnet",
    445: "SMB file sharing",
    3389: "Remote Desktop",
    5900: "VNC",
    5432: "PostgreSQL",
    3306: "MySQL",
    27017: "MongoDB",
    6379: "Redis",
    9200: "Elasticsearch",
}


async def _powershell(script: str) -> Any:
    """Run a PowerShell snippet that emits JSON, and parse it."""
    if sys.platform != "win32" or not shutil.which("powershell"):
        raise SkillError("this check is only available on Windows")

    process = await asyncio.create_subprocess_exec(
        "powershell", "-NoProfile", "-NonInteractive", "-Command", script,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        stdin=asyncio.subprocess.DEVNULL,
    )
    try:
        stdout, stderr = await asyncio.wait_for(process.communicate(), PS_TIMEOUT)
    except TimeoutError:
        process.kill()
        await process.wait()
        raise SkillError("the security check timed out") from None

    text = stdout.decode("utf-8", errors="replace").strip()
    if not text:
        detail = stderr.decode("utf-8", errors="replace").strip()[:200]
        raise SkillError(f"no result from the security check{': ' + detail if detail else ''}")
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise SkillError(f"could not read the security check output: {exc}") from exc


@skill(
    name="security_posture",
    capability="security.audit",
    description=(
        "Check this machine's security posture: antivirus and real-time protection, "
        "firewall profiles, and whether definitions are current. Read only."
    ),
    parameters={},
    summarise=lambda _: "Check antivirus and firewall status",
)
async def security_posture() -> dict[str, Any]:
    findings: dict[str, Any] = {}
    concerns: list[str] = []

    try:
        defender = await _powershell(
            "$s = Get-MpComputerStatus; "
            "[pscustomobject]@{ "
            "  antivirusEnabled = $s.AntivirusEnabled; "
            "  realTimeProtection = $s.RealTimeProtectionEnabled; "
            "  behaviorMonitor = $s.BehaviorMonitorEnabled; "
            "  tamperProtection = $s.IsTamperProtected; "
            "  signatureAgeDays = $s.AntivirusSignatureAge "
            "} | ConvertTo-Json -Compress"
        )
        findings["defender"] = defender
        if not defender.get("antivirusEnabled"):
            concerns.append("Microsoft Defender antivirus is turned off")
        if not defender.get("realTimeProtection"):
            concerns.append("Real-time protection is off")
        age = defender.get("signatureAgeDays")
        if isinstance(age, int | float) and age > 7:
            concerns.append(f"Virus definitions are {int(age)} days old")
    except SkillError as exc:
        findings["defender"] = {"error": str(exc)}

    try:
        firewall = await _powershell(
            "Get-NetFirewallProfile | Select-Object Name, Enabled | ConvertTo-Json -Compress"
        )
        profiles = firewall if isinstance(firewall, list) else [firewall]
        findings["firewall"] = profiles
        for profile in profiles:
            # PowerShell renders the Enabled enum as 1/0 or True/False depending on host.
            if profile.get("Enabled") in (0, False, "False"):
                concerns.append(f"Firewall is off for the {profile.get('Name')} profile")
    except SkillError as exc:
        findings["firewall"] = {"error": str(exc)}

    return {"findings": findings, "concerns": concerns, "clear": not concerns}


@skill(
    name="listening_ports",
    capability="system.network.read",
    description=(
        "List network ports this machine is listening on, flagging services exposed "
        "beyond loopback. Read only."
    ),
    parameters={},
    summarise=lambda _: "List listening network ports",
)
async def listening_ports() -> dict[str, Any]:
    def _collect() -> tuple[list[dict[str, Any]], list[str]]:
        listening: list[dict[str, Any]] = []
        exposed: list[str] = []

        for conn in psutil.net_connections(kind="inet"):
            if conn.status != psutil.CONN_LISTEN or not conn.laddr:
                continue
            address, port = conn.laddr.ip, conn.laddr.port
            name = ""
            if conn.pid:
                try:
                    name = psutil.Process(conn.pid).name()
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    name = ""

            # Loopback-only is fine; anything else is reachable from the network.
            public = address not in ("127.0.0.1", "::1")
            entry = {
                "address": address,
                "port": port,
                "process": name,
                "pid": conn.pid,
                "exposedBeyondLoopback": public,
                "service": NOTABLE_PORTS.get(port),
            }
            listening.append(entry)
            if public and port in NOTABLE_PORTS:
                exposed.append(f"{NOTABLE_PORTS[port]} on port {port} ({name or 'unknown'})")

        listening.sort(key=lambda e: e["port"])
        return listening, exposed

    ports, exposed = await asyncio.to_thread(_collect)
    return {"count": len(ports), "ports": ports, "notableExposed": exposed}


@skill(
    name="startup_items",
    capability="security.audit",
    description=(
        "List programs configured to run at startup, from the registry run keys and "
        "the Startup folders. Read only — persistence is where unwanted software hides."
    ),
    parameters={},
    summarise=lambda _: "List programs that run at startup",
)
async def startup_items() -> dict[str, Any]:
    items = await _powershell(
        "$out = @(); "
        "foreach ($k in @("
        "  'HKLM:\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Run',"
        "  'HKCU:\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Run')) { "
        "  if (Test-Path $k) { "
        "    $p = Get-ItemProperty $k; "
        "    foreach ($n in $p.PSObject.Properties.Name) { "
        "      if ($n -notlike 'PS*') { "
        "        $out += [pscustomobject]@{ name = $n; command = [string]$p.$n; source = $k } } } } }; "
        "foreach ($f in @($env:APPDATA, $env:ProgramData)) { "
        "  $d = Join-Path $f 'Microsoft\\Windows\\Start Menu\\Programs\\Startup'; "
        "  if (Test-Path $d) { "
        "    Get-ChildItem $d -File -ErrorAction SilentlyContinue | ForEach-Object { "
        "      $out += [pscustomobject]@{ name = $_.Name; command = $_.FullName; source = 'Startup folder' } } } }; "
        "ConvertTo-Json -InputObject @($out) -Compress"
    )
    entries = items if isinstance(items, list) else [items]
    return {"count": len(entries), "items": entries}


@skill(
    name="check_updates",
    capability="security.audit",
    description="Check whether Windows updates are pending. Read only; installs nothing.",
    parameters={},
    summarise=lambda _: "Check for pending Windows updates",
)
async def check_updates() -> dict[str, Any]:
    result = await _powershell(
        "try { "
        "  $s = New-Object -ComObject Microsoft.Update.Session; "
        "  $r = $s.CreateUpdateSearcher().Search('IsInstalled=0 and Type=''Software'''); "
        "  $u = @($r.Updates | ForEach-Object { $_.Title }); "
        "  [pscustomobject]@{ pending = $u.Count; titles = $u } | ConvertTo-Json -Compress "
        "} catch { [pscustomobject]@{ error = $_.Exception.Message } | ConvertTo-Json -Compress }"
    )
    if isinstance(result, dict) and result.get("error"):
        raise SkillError(f"could not check for updates: {result['error']}")
    return result
