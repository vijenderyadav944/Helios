#!/usr/bin/env python3
"""HELIOS companion — a reference device agent.

Runs on any machine with Python and a network route to the Helios daemon. It is the
other half of the pairing protocol, and exists for two reasons: to prove the path works
end to end without waiting for a mobile app, and to be the thing a real Android or iOS
client is written against.

    python companion.py pair --host 192.168.1.20 --code 123456 --name "Pixel 8"
    python companion.py run  --skill read_telemetry
    python companion.py ask  "how is the machine doing"

The token lands in `companion.json` beside this file. It is a bearer credential for
whatever the desktop has granted this device — treat it like one.

Only the standard library, so it can be dropped onto anything.
"""

from __future__ import annotations

import argparse
import json
import socket
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

STATE = Path(__file__).with_name("companion.json")
TIMEOUT = 30


def load_state() -> dict[str, Any]:
    if STATE.exists():
        try:
            return json.loads(STATE.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            print("companion.json is unreadable; pair again", file=sys.stderr)
    return {}


def save_state(state: dict[str, Any]) -> None:
    STATE.write_text(json.dumps(state, indent=2), encoding="utf-8")


def call(
    host: str, port: int, path: str, payload: dict[str, Any] | None = None,
    token: str | None = None, method: str | None = None,
) -> dict[str, Any]:
    url = f"http://{host}:{port}{path}"
    data = json.dumps(payload).encode() if payload is not None else None
    request = urllib.request.Request(url, data=data, method=method or ("POST" if data else "GET"))
    request.add_header("Content-Type", "application/json")
    if token:
        request.add_header("X-Helios-Device", token)

    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            return json.loads(response.read().decode())
    except urllib.error.HTTPError as exc:
        body = exc.read().decode(errors="replace")
        try:
            detail = json.loads(body).get("detail", body)
        except json.JSONDecodeError:
            detail = body
        raise SystemExit(f"helios said no ({exc.code}): {detail}") from exc
    except urllib.error.URLError as exc:
        raise SystemExit(
            f"could not reach helios at {host}:{port} — {exc.reason}\n"
            f"The daemon binds to loopback by default, which a second device cannot "
            f"reach. Start it with `helios serve --host 0.0.0.0` to allow this."
        ) from exc


def cmd_pair(args: argparse.Namespace) -> None:
    name = args.name or socket.gethostname()
    result = call(
        args.host, args.port, "/api/device/pair",
        {"code": args.code, "name": name, "kind": args.kind},
    )
    save_state({
        "host": args.host, "port": args.port,
        "token": result["token"], "deviceId": result["deviceId"], "name": result["name"],
    })
    print(f"paired as {result['name']} ({result['deviceId']})")
    print(f"granted: {', '.join(result['grants']) or 'nothing yet'}")
    print(f"token saved to {STATE}")


def _connected() -> dict[str, Any]:
    state = load_state()
    if not state.get("token"):
        raise SystemExit("not paired yet — run `companion.py pair --host … --code …`")
    return state


def cmd_hello(args: argparse.Namespace) -> None:
    state = _connected()
    result = call(state["host"], state["port"], "/api/device/hello", token=state["token"])
    print(f"connected to {result['host']['name']} as {result['name']}")
    print(f"granted: {', '.join(result['grants']) or 'nothing'}")


def cmd_run(args: argparse.Namespace) -> None:
    state = _connected()
    payload = {"skill": args.skill, "args": json.loads(args.args) if args.args else {}}
    result = call(state["host"], state["port"], "/api/device/run", payload, state["token"])
    print(json.dumps(result["result"], indent=2)[:4000])


def cmd_ask(args: argparse.Namespace) -> None:
    state = _connected()
    result = call(
        state["host"], state["port"], "/api/device/command",
        {"text": " ".join(args.text)}, state["token"],
    )
    print(result["reply"])


def main() -> None:
    parser = argparse.ArgumentParser(description="HELIOS companion device agent")
    sub = parser.add_subparsers(dest="command", required=True)

    pair = sub.add_parser("pair", help="redeem a pairing code")
    pair.add_argument("--host", required=True, help="the machine running Helios")
    pair.add_argument("--port", type=int, default=8787)
    pair.add_argument("--code", required=True, help="the six digits shown on that screen")
    pair.add_argument("--name", help="what to call this device (default: hostname)")
    pair.add_argument("--kind", default="phone",
                      choices=["phone", "tablet", "laptop", "desktop", "server", "watch", "other"])
    pair.set_defaults(func=cmd_pair)

    hello = sub.add_parser("hello", help="check the connection and see what is granted")
    hello.set_defaults(func=cmd_hello)

    run = sub.add_parser("run", help="run a granted skill")
    run.add_argument("--skill", required=True)
    run.add_argument("--args", help="JSON object of arguments")
    run.set_defaults(func=cmd_run)

    ask = sub.add_parser("ask", help="send a request in plain language")
    ask.add_argument("text", nargs="+")
    ask.set_defaults(func=cmd_ask)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
