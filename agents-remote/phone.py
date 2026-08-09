#!/usr/bin/env python3
"""Helios phone companion — runs on Android under Termux.

    pkg install python termux-api      # and the Termux:API app from F-Droid
    python phone.py pair 192.168.1.42 483920
    python phone.py serve

`serve` connects out to Helios and holds the line, because a phone has no reachable
port — it sits behind NAT, changes networks and sleeps. Helios queues work; this asks
for it. That inverts who dials without inverting who decides.

Standard library only, so it runs on a bare Termux install.

Two rules this file will not break, whatever Helios asks:

  * It never types a password, PIN or unlock. Not implemented, not toggleable. A
    credential Helios could replay is one anyone reaching Helios could replay.
  * It only does what is in ACTIONS. An unknown action is refused here, on the device
    the user is holding — the phone gets the last word, not the PC.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request

STATE = os.path.expanduser("~/.helios-phone.json")
TIMEOUT = 40


# ---- the things this phone can do -------------------------------------------
#
# Each returns something JSON-serialisable. Anything not here does not exist as far as
# Helios is concerned, and `offers` below is built from this dict — so the advertised
# list can never drift from what is actually implemented.


def _termux(command: list[str], parse_json: bool = False):
    if not shutil.which(command[0]):
        raise RuntimeError(
            f"{command[0]} is missing. Install Termux:API from F-Droid, then "
            f"`pkg install termux-api`."
        )
    out = subprocess.run(command, capture_output=True, text=True, timeout=30)
    if out.returncode != 0:
        raise RuntimeError(out.stderr.strip()[:200] or f"{command[0]} failed")
    text = out.stdout.strip()
    return json.loads(text) if parse_json and text else text


def act_notify(title: str = "Helios", content: str = "") -> dict:
    _termux(["termux-notification", "--title", title, "--content", content])
    return {"shown": True}


def act_battery() -> dict:
    return _termux(["termux-battery-status"], parse_json=True)


def act_speak(text: str = "") -> dict:
    _termux(["termux-tts-speak", text])
    return {"spoke": text[:80]}


def act_vibrate(ms: int = 500) -> dict:
    _termux(["termux-vibrate", "-d", str(int(ms))])
    return {"vibrated": ms}


def act_clipboard_set(text: str = "") -> dict:
    _termux(["termux-clipboard-set", text])
    return {"copied": len(text)}


def act_clipboard_get() -> dict:
    return {"text": _termux(["termux-clipboard-get"])}


def act_torch(on: bool = True) -> dict:
    _termux(["termux-torch", "on" if on else "off"])
    return {"torch": bool(on)}


def act_volume(stream: str = "music", level: int = 5) -> dict:
    _termux(["termux-volume", stream, str(int(level))])
    return {"stream": stream, "level": level}


def act_open_url(url: str = "") -> dict:
    if not url.startswith(("http://", "https://")):
        raise RuntimeError("only http and https links can be opened")
    _termux(["termux-open-url", url])
    return {"opened": url}


def act_ping() -> dict:
    return {"ok": True, "at": time.strftime("%H:%M:%S")}


ACTIONS = {
    "notify": act_notify,
    "battery": act_battery,
    "speak": act_speak,
    "vibrate": act_vibrate,
    "clipboard.set": act_clipboard_set,
    "clipboard.get": act_clipboard_get,
    "torch": act_torch,
    "volume": act_volume,
    "open_url": act_open_url,
    "ping": act_ping,
}

# Deliberately absent: anything that unlocks the device, types a credential, reads SMS,
# or sends a message on the user's behalf. The first two are refused on principle; the
# others are outward-facing or private enough that they need their own consent design,
# not a line in this dict.


# ---- talking to Helios -------------------------------------------------------


def state() -> dict:
    try:
        with open(STATE) as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return {}


def save(data: dict) -> None:
    with open(STATE, "w") as handle:
        json.dump(data, handle)
    os.chmod(STATE, 0o600)   # the token is a credential


def call(path: str, body: dict | None = None, timeout: int = TIMEOUT):
    saved = state()
    if not saved.get("host") or not saved.get("token"):
        raise SystemExit("Not paired yet. Run: python phone.py pair <helios-ip> <code>")

    request = urllib.request.Request(
        f"http://{saved['host']}:8787{path}",
        data=json.dumps(body).encode() if body is not None else None,
        headers={"X-Device-Token": saved["token"], "Content-Type": "application/json"},
        method="POST" if body is not None else "GET",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.load(response)


def pair(host: str, code: str) -> None:
    name = state().get("name") or f"{os.uname().nodename} phone"
    request = urllib.request.Request(
        f"http://{host}:8787/api/device/pair",
        data=json.dumps({"code": code, "name": name, "kind": "phone"}).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            paired = json.load(response)
    except urllib.error.HTTPError as exc:
        raise SystemExit(f"Pairing refused: {json.load(exc).get('detail', exc.reason)}")
    except OSError as exc:
        raise SystemExit(
            f"Could not reach Helios at {host}:8787 — {exc}\n\n"
            f"On the computer, start it so this network can see it:\n"
            f"    helios serve --host 0.0.0.0\n"
            f"and make sure both devices are on the same Wi-Fi."
        )

    save({"host": host, "token": paired["token"], "name": name})
    print(f"Paired as {name}.")
    print(f"Granted: {', '.join(paired.get('grants', [])) or 'nothing yet'}")
    print("\nNow run:  python phone.py serve")


def serve() -> None:
    """Hold the line: advertise, then long-poll for work until stopped."""
    offers = sorted(ACTIONS)
    call("/api/device/offers", {"offers": offers})
    print(f"Connected. This phone offers: {', '.join(offers)}")
    print("Leave this running. Ctrl+C to stop.\n")

    backoff = 1.0
    while True:
        try:
            answer = call("/api/device/next", timeout=40)
            backoff = 1.0
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403):
                raise SystemExit("This device was revoked. Pair again to reconnect.")
            time.sleep(backoff)
            backoff = min(backoff * 2, 30)
            continue
        except (OSError, ValueError):
            # A dropped poll is normal on a phone: the screen locked, Wi-Fi moved.
            # Back off and re-offer, since Helios forgets offers when it restarts.
            time.sleep(backoff)
            backoff = min(backoff * 2, 30)
            try:
                call("/api/device/offers", {"offers": offers})
            except Exception:
                pass
            continue

        job = answer.get("job")
        if not job:
            continue

        action = job.get("action", "")
        print(f"  -> {action} {job.get('args') or ''}")
        try:
            handler = ACTIONS.get(action)
            if handler is None:
                # Refused here, on the device in the user's hand.
                raise RuntimeError(f"this phone does not do '{action}'")
            result = handler(**(job.get("args") or {}))
            call("/api/device/result", {"id": job["id"], "result": result})
        except Exception as exc:
            call("/api/device/result", {"id": job["id"], "error": str(exc)[:300]})
            print(f"     refused: {exc}")


def main() -> None:
    args = sys.argv[1:]
    if not args:
        print(__doc__)
        return
    if args[0] == "pair" and len(args) >= 3:
        pair(args[1], args[2])
    elif args[0] == "serve":
        serve()
    elif args[0] == "ping":
        print(call("/api/device/hello"))
    else:
        print(__doc__)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nStopped.")
