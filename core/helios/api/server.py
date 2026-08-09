"""REST + WebSocket API.

The HUD never talks to a model provider directly — it talks to this, and this talks to
the orchestrator. That keeps the permission engine and the privacy tier on the only
path that exists.

Auth: the daemon writes a random token to `<data dir>/token` on first run and requires
it on every request. The browser never sees it — the Vite dev proxy (and the Tauri
shell in production) reads the file locally and injects the header. Without this, any
web page you visit could POST to 127.0.0.1:8787 and drive your machine.
"""

from __future__ import annotations

import asyncio
import base64
import logging
import secrets
from contextlib import asynccontextmanager
from collections.abc import AsyncIterator
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Request, WebSocket, WebSocketDisconnect
from starlette.websockets import WebSocketState
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

from helios import __version__
from helios.bus import Event, bus
from helios.config import (
    ProviderConfig,
    Settings,
    data_dir,
    delete_secret,
    get_secret,
    mask,
    secret_source,
    set_secret,
)
from helios.orchestrator import orchestrator
from helios.permissions import audit_log, permission_engine as engine
from helios.permissions.levels import Level, by_level
from helios.providers import catalog, model_router as router
from helios.voice import voice_pipeline
from helios.voice import stt, tts

log = logging.getLogger(__name__)

ALLOWED_ORIGINS = [
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:1420",  # Tauri dev
    "tauri://localhost",
    "https://tauri.localhost",
]


def load_token() -> str:
    path = data_dir() / "token"
    if path.exists():
        token = path.read_text(encoding="utf-8").strip()
        if token:
            return token
    token = secrets.token_urlsafe(32)
    path.write_text(token, encoding="utf-8")
    log.info("generated a new API token at %s", path)
    return token


TOKEN = load_token()


async def require_token(x_helios_token: str | None = Header(default=None)) -> None:
    if not x_helios_token or not secrets.compare_digest(x_helios_token, TOKEN):
        raise HTTPException(status_code=401, detail="invalid or missing X-Helios-Token")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    await orchestrator.start()
    try:
        yield
    finally:
        await orchestrator.stop()


app = FastAPI(
    title="HELIOS",
    version=__version__,
    description="Local orchestrator API for the HELIOS AI Operating System",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

guarded = [Depends(require_token)]

from helios.api.workforce_routes import router as workforce_router  # noqa: E402

# Token-gated like everything else — installing a worker is at least as consequential
# as anything else on this surface.
app.include_router(workforce_router, dependencies=guarded)


# ---- system ---------------------------------------------------------------


@app.get("/api/health")
async def health() -> dict[str, Any]:
    """Unauthenticated liveness probe. Reveals nothing beyond 'the daemon is up'."""
    return {"ok": True, "version": __version__}


@app.get("/api/state", dependencies=guarded)
async def state() -> dict[str, Any]:
    return orchestrator.snapshot()


@app.get("/api/env", dependencies=guarded)
async def environment() -> dict[str, Any]:
    """What `.env` is contributing. Names and sources only — never values."""
    from helios import env

    return env.describe()


@app.get("/api/events", dependencies=guarded)
async def events(pattern: str = "*", limit: int = 100) -> dict[str, Any]:
    return {"events": [e.to_json() for e in bus.recent(pattern, limit)]}


# ---- conversation ---------------------------------------------------------


class CommandBody(BaseModel):
    text: str = Field(min_length=1, max_length=8000)
    speak: bool = False
    origin: str = "text"


@app.post("/api/command", dependencies=guarded)
async def command(body: CommandBody) -> dict[str, Any]:
    from helios.voice import speakable

    reply = await orchestrator.handle_command(
        body.text, origin=body.origin, speak=body.speak
    )
    # Two forms of the same answer: one to read, one to hear. Reading a file path or a
    # markdown table aloud is how a useful reply becomes an unbearable one.
    return {"reply": reply, "spoken": speakable(reply)}


# ---- providers ------------------------------------------------------------


@app.get("/api/providers", dependencies=guarded)
async def providers() -> dict[str, Any]:
    out = []
    for spec in catalog.CATALOG.values():
        conn = router.connection(spec.id)
        out.append(
            {
                "id": spec.id,
                "name": spec.name,
                "adapter": spec.adapter,
                "tier": spec.tier,
                "isLocal": spec.is_local,
                "needsKey": spec.needs_key,
                "capabilities": sorted(spec.capabilities),
                "docs": spec.docs,
                "note": spec.note,
                "requires": list(spec.requires),
                "editableUrl": spec.editable_url,
                "baseUrl": conn.base_url if conn else spec.base_url,
                "defaultModel": conn.default_model if conn else spec.default_model,
                "enabled": bool(conn and conn.enabled),
                "configured": bool(conn and conn.configured),
                "keyPreview": mask(get_secret(spec.id)) if spec.needs_key else None,
                # So the UI can say "managed in .env" instead of offering an edit box
                # that would be silently overridden.
                "keySource": secret_source(spec.id) if spec.needs_key else None,
            }
        )
    out.sort(key=lambda p: (p["tier"], p["name"].lower()))
    return {"providers": out}


class ConnectBody(BaseModel):
    api_key: str | None = None
    base_url: str | None = None
    default_model: str | None = None
    extra: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True


@app.post("/api/providers/{provider_id}", dependencies=guarded)
async def connect_provider(provider_id: str, body: ConnectBody) -> dict[str, Any]:
    spec = catalog.get(provider_id)
    if spec is None:
        raise HTTPException(404, f"unknown provider '{provider_id}'")

    settings = Settings.load()
    cfg = settings.providers.get(provider_id) or ProviderConfig()
    if body.api_key:
        set_secret(provider_id, body.api_key)  # keyring, never settings.json
    if body.base_url is not None:
        cfg.base_url = body.base_url or None
    if body.default_model is not None:
        cfg.default_model = body.default_model or None
    if body.extra:
        cfg.extra.update(body.extra)
    cfg.enabled = body.enabled

    settings.providers[provider_id] = cfg
    settings.save()
    router.reload(settings)

    ok, detail = await router.test(provider_id)

    # "Connected" has to mean "verified working". Leaving a provider enabled after a
    # failed check would let the router present an unreachable endpoint as the live
    # route for a task, which is a lie the user only discovers mid-request.
    if body.enabled and not ok:
        cfg.enabled = False
        settings.providers[provider_id] = cfg
        settings.save()
        router.reload(settings)

    await bus.publish(
        "provider.connected",
        {"provider": provider_id, "enabled": cfg.enabled, "ok": ok, "detail": detail},
        source="api",
    )
    return {"ok": ok, "detail": detail, "provider": provider_id, "enabled": cfg.enabled}


@app.delete("/api/providers/{provider_id}", dependencies=guarded)
async def disconnect_provider(provider_id: str) -> dict[str, Any]:
    settings = Settings.load()
    settings.providers.pop(provider_id, None)
    settings.save()
    delete_secret(provider_id)
    router.reload(settings)
    await bus.publish("provider.disconnected", {"provider": provider_id}, source="api")
    return {"ok": True}


@app.post("/api/providers/{provider_id}/test", dependencies=guarded)
async def test_provider(provider_id: str) -> dict[str, Any]:
    ok, detail = await router.test(provider_id)
    return {"ok": ok, "detail": detail}


@app.get("/api/providers/{provider_id}/models", dependencies=guarded)
async def provider_models(provider_id: str, refresh: bool = False) -> dict[str, Any]:
    try:
        models = await router.list_models(provider_id, refresh=refresh)
    except Exception as exc:
        raise HTTPException(400, str(exc)) from exc
    return {
        "models": [
            {"id": m.id, "name": m.name, "context": m.context} for m in models
        ]
    }


class RoutingBody(BaseModel):
    conversation: str | None = None
    reasoning: str | None = None
    code: str | None = None
    vision: str | None = None
    embedding: str | None = None
    fast: str | None = None
    max_privacy_tier: int | None = None
    prefer_local: bool | None = None


@app.get("/api/routing", dependencies=guarded)
async def get_routing() -> dict[str, Any]:
    settings = Settings.load()
    resolved: dict[str, Any] = {}
    for task in ("conversation", "reasoning", "code", "vision", "embedding", "fast"):
        try:
            route = router.resolve(task)  # type: ignore[arg-type]
            resolved[task] = {
                "provider": route.provider,
                "model": route.model,
                "tier": route.tier,
                "reason": route.reason,
            }
        except Exception as exc:
            resolved[task] = {"error": str(exc)}
    return {"config": settings.routing.model_dump(), "resolved": resolved}


@app.put("/api/routing", dependencies=guarded)
async def set_routing(body: RoutingBody) -> dict[str, Any]:
    settings = Settings.load()
    for key, value in body.model_dump(exclude_none=True).items():
        setattr(settings.routing, key, value)
    settings.save()
    router.reload(settings)
    await bus.publish("routing.changed", settings.routing.model_dump(), source="api")
    return {"ok": True, "config": settings.routing.model_dump()}


# ---- voice ----------------------------------------------------------------


@app.get("/api/voice", dependencies=guarded)
async def voice_status() -> dict[str, Any]:
    voice_pipeline.reload()
    return voice_pipeline.status()


class VoiceSettingsBody(BaseModel):
    enabled: bool | None = None
    wake_word_enabled: bool | None = None
    wake_threshold: float | None = None
    stt_provider: str | None = None
    stt_model: str | None = None
    tts_provider: str | None = None
    tts_voice: str | None = None
    tts_speed: float | None = None


@app.put("/api/voice", dependencies=guarded)
async def set_voice(body: VoiceSettingsBody) -> dict[str, Any]:
    settings = Settings.load()
    for key, value in body.model_dump(exclude_none=True).items():
        setattr(settings.voice, key, value)
    settings.save()
    voice_pipeline.reload(settings)

    if settings.voice.wake_word_enabled and not voice_pipeline.listening:
        try:
            await voice_pipeline.start_listening()
        except Exception as exc:
            return {"ok": True, "warning": str(exc), "voice": voice_pipeline.status()}
    elif not settings.voice.wake_word_enabled and voice_pipeline.listening:
        await voice_pipeline.stop_listening()

    return {"ok": True, "voice": voice_pipeline.status()}


class VoiceKeyBody(BaseModel):
    engine_id: str
    api_key: str


@app.post("/api/voice/key", dependencies=guarded)
async def set_voice_key(body: VoiceKeyBody) -> dict[str, Any]:
    """Voice engines reuse provider keyring entries where the vendor is the same."""
    set_secret(body.engine_id, body.api_key)
    return {"ok": True, "engines": {"stt": stt.available(), "tts": tts.available()}}


@app.post("/api/voice/transcribe", dependencies=guarded)
async def transcribe(request: Request) -> dict[str, Any]:
    """Push-to-talk: the HUD records the clip and posts raw WAV bytes here."""
    audio = await request.body()
    if not audio:
        raise HTTPException(400, "no audio received")
    try:
        result = await voice_pipeline.transcribe(audio)
    except Exception as exc:
        raise HTTPException(400, str(exc)) from exc
    return {
        "text": result.transcript,
        "engine": result.engine,
        "model": result.model,
        "latency": round(result.latency, 3),
    }


class SpeakBody(BaseModel):
    text: str = Field(min_length=1, max_length=5000)


@app.post("/api/voice/speak", dependencies=guarded)
async def speak(body: SpeakBody) -> Response:
    try:
        speech = await voice_pipeline.speak(body.text)
    except Exception as exc:
        raise HTTPException(400, str(exc)) from exc
    media = "audio/wav" if speech.fmt == "wav" else "audio/mpeg"
    return Response(content=speech.audio, media_type=media)


# ---- device mesh ----------------------------------------------------------
#
# Two audiences here. The `/api/mesh/*` routes are for the user, behind the usual
# token. The `/api/device/*` routes are for a paired device, authenticated by its own
# token — deliberately a different credential, so revoking a phone does not require
# rotating the one the HUD uses.


@app.get("/api/mesh", dependencies=guarded)
async def mesh_state() -> dict[str, Any]:
    from helios.mesh import device_registry as registry
    from helios.mesh import pairing_session as pairing

    session = pairing.session
    return {
        "devices": registry.snapshot(),
        "pairing": session.to_json() if session else None,
        "thisDevice": _this_device(),
    }


@app.post("/api/mesh/pair", dependencies=guarded)
async def open_pairing() -> dict[str, Any]:
    from helios.mesh import pairing_session as pairing

    session = await pairing.begin()
    return {"pairing": session.to_json(), "connect": _this_device()}


@app.delete("/api/mesh/pair", dependencies=guarded)
async def close_pairing() -> dict[str, Any]:
    from helios.mesh import pairing_session as pairing

    await pairing.cancel()
    return {"ok": True}


class GrantBody(BaseModel):
    capability: str
    allow: bool = True


@app.post("/api/mesh/{device_id}/grant", dependencies=guarded)
async def set_grant(device_id: str, body: GrantBody) -> dict[str, Any]:
    from helios.mesh import device_registry as registry
    from helios.permissions.levels import CAPABILITIES, Level

    if body.capability not in CAPABILITIES:
        raise HTTPException(400, f"unknown capability '{body.capability}'")
    if body.allow and CAPABILITIES[body.capability].level >= Level.HIGH:
        # A remote device asking for a level 3+ capability is the shape of the worst
        # thing that can go wrong here. Granting it needs more than one API call.
        raise HTTPException(
            403,
            f"'{body.capability}' is level {int(CAPABILITIES[body.capability].level)} — "
            f"remote devices cannot be granted level 3 or above",
        )

    changed = (
        registry.grant(device_id, body.capability)
        if body.allow
        else registry.ungrant(device_id, body.capability)
    )
    if not changed:
        raise HTTPException(404, "no such device, or the grant was already as requested")
    return {"ok": True}


@app.delete("/api/mesh/{device_id}", dependencies=guarded)
async def revoke_device(device_id: str, forget: bool = False) -> dict[str, Any]:
    from helios.mesh import device_registry as registry

    ok = registry.forget(device_id) if forget else registry.revoke(device_id)
    if not ok:
        raise HTTPException(404, "no such device")
    await bus.publish("mesh.revoked", {"device": device_id}, source="device")
    return {"ok": True}


@app.post("/api/mesh/revoke-all", dependencies=guarded)
async def emergency_disconnect() -> dict[str, Any]:
    """Drop every paired device at once."""
    from helios.mesh import device_registry as registry

    count = registry.revoke_all()
    await bus.publish("mesh.revoked_all", {"count": count}, source="device")
    return {"ok": True, "revoked": count}


# ---- routes a paired device calls -----------------------------------------


class RedeemBody(BaseModel):
    code: str = Field(min_length=4, max_length=12)
    name: str = Field(min_length=1, max_length=60)
    kind: str = "phone"


@app.post("/api/device/pair")
async def redeem_pairing(body: RedeemBody, request: Request) -> dict[str, Any]:
    """Unauthenticated by design — the pairing code *is* the authentication."""
    from helios.mesh import PairingError
    from helios.mesh import pairing_session as pairing

    try:
        device = await pairing.redeem(
            body.code,
            name=body.name,
            kind=body.kind,
            address=request.client.host if request.client else "",
        )
    except PairingError as exc:
        raise HTTPException(403, str(exc)) from exc

    return {
        "deviceId": device.id,
        "token": device.token,  # the only time this is ever returned
        "name": device.name,
        "grants": device.grants,
    }


async def _device_from(x_helios_device: str | None = Header(default=None)):
    from helios.mesh import device_registry as registry

    device = registry.authenticate(x_helios_device or "")
    if device is None:
        raise HTTPException(401, "unknown or revoked device")
    return device


@app.get("/api/device/hello")
async def device_hello(request: Request, device=Depends(_device_from)) -> dict[str, Any]:
    from helios.mesh import device_registry as registry

    registry.touch(device, request.client.host if request.client else "")
    return {
        "name": device.name,
        "grants": device.grants,
        "host": _this_device(),
    }


@app.get("/companion.py")
async def companion_script() -> Response:
    """Serve the phone companion so it can be fetched with one curl.

    Deliberately unauthenticated: a phone has no token until it pairs, so requiring one
    here would be a chicken-and-egg problem solved by USB cables. What it serves is our
    own open-source script — the same file that is in the repo, with no secrets in it —
    and the pairing code is still what actually grants anything.
    """
    from pathlib import Path

    script = Path(__file__).resolve().parent.parent.parent.parent / "agents-remote" / "phone.py"
    if not script.exists():
        raise HTTPException(404, "the companion script is not in this checkout")
    return Response(script.read_text(encoding="utf-8"), media_type="text/plain")


# ---- the other direction: Helios asking the device --------------------------
#
# A phone has no reachable port, so it connects out and holds the line. That inverts
# who dials without inverting who decides.


class DeviceOffersBody(BaseModel):
    offers: list[str] = Field(default_factory=list)


@app.post("/api/device/offers")
async def device_offers(body: DeviceOffersBody, device=Depends(_device_from)) -> dict[str, Any]:
    """The device says what it can do. Advertised, never assumed."""
    from helios.mesh.jobs import jobs

    return {"device": device.name, "offers": jobs.declare(device.id, body.offers)}


@app.get("/api/device/next")
async def device_next(device=Depends(_device_from)) -> dict[str, Any]:
    """Long-poll for work. Returns empty when there is none, and the device reconnects."""
    from helios.mesh.jobs import jobs

    job = await jobs.next_job(device.id)
    return {"job": job.to_json() if job else None}


class DeviceResultBody(BaseModel):
    id: str
    result: Any = None
    error: str = ""


@app.post("/api/device/result")
async def device_result(body: DeviceResultBody, device=Depends(_device_from)) -> dict[str, Any]:
    from helios.mesh.jobs import jobs

    return {"accepted": jobs.complete(body.id, body.result, body.error)}


class DeviceSkillBody(BaseModel):
    skill: str
    args: dict[str, Any] = Field(default_factory=dict)


@app.post("/api/device/run")
async def device_run(
    body: DeviceSkillBody, request: Request, device=Depends(_device_from)
) -> dict[str, Any]:
    """Run a skill on behalf of a paired device, within what it has been granted."""
    from helios.mesh import device_registry as registry
    from helios.skills import SkillError, skill_registry

    registry.touch(device, request.client.host if request.client else "")

    target = skill_registry.get(body.skill)
    if target is None:
        raise HTTPException(404, f"no skill called '{body.skill}'")
    if not device.may(target.capability):
        # Checked here as well as in the permission engine: the engine gates *what*,
        # this gates *who*, and a device should never reach the engine for something
        # it was never granted.
        raise HTTPException(
            403,
            f"{device.name} is not granted '{target.capability}'. "
            f"Grant it in Settings if that is what you want.",
        )

    try:
        result = await skill_registry.run(
            body.skill, body.args, actor=f"device:{device.name}"
        )
    except SkillError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"result": result}


class DeviceCommandBody(BaseModel):
    text: str = Field(min_length=1, max_length=4000)


@app.post("/api/device/command")
async def device_command(
    body: DeviceCommandBody, request: Request, device=Depends(_device_from)
) -> dict[str, Any]:
    """A spoken or typed request forwarded from a paired device."""
    from helios.mesh import device_registry as registry
    from helios.voice import speakable

    registry.touch(device, request.client.host if request.client else "")
    reply = await orchestrator.handle_command(body.text, origin=f"device:{device.name}")
    return {"reply": reply, "spoken": speakable(reply)}


def _this_device() -> dict[str, Any]:
    """How a companion should reach this machine."""
    import socket

    settings = Settings.load()
    addresses = []
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            address = info[4][0]
            if not address.startswith(("127.", "169.254.")) and address not in addresses:
                addresses.append(address)
    except OSError:
        pass

    return {
        "name": socket.gethostname(),
        "port": settings.server.port,
        "addresses": addresses,
        # Loopback-only binding means a phone cannot reach it yet. Say so rather than
        # letting someone wonder why pairing times out.
        "reachable": settings.server.host not in ("127.0.0.1", "localhost", "::1"),
        "bind": settings.server.host,
    }


# ---- skills and plans -----------------------------------------------------


@app.get("/api/skills", dependencies=guarded)
async def skills() -> dict[str, Any]:
    """Everything Helios can actually do, with the level each action costs."""
    from helios.skills import skill_registry

    return {"skills": [s.to_json() for s in skill_registry.all()]}


def _planner() -> Any:
    from helios.agents import PlannerAgent

    agent = orchestrator.agents.get("planner")
    if not isinstance(agent, PlannerAgent):
        raise HTTPException(503, "the planner agent is not running")
    return agent


@app.get("/api/plans", dependencies=guarded)
async def plans(limit: int = 10) -> dict[str, Any]:
    return {"plans": _planner().recent(limit)}


class PlanDecisionBody(BaseModel):
    approved: bool


@app.post("/api/plans/{plan_id}", dependencies=guarded)
async def decide_plan(plan_id: str, body: PlanDecisionBody) -> dict[str, Any]:
    if not _planner().resolve(plan_id, body.approved):
        raise HTTPException(404, "no plan is waiting on that id")
    return {"ok": True}


# ---- memory ---------------------------------------------------------------


def _memory() -> Any:
    from helios.memory import MemoryAgent

    agent = orchestrator.agents.get("memory")
    if not isinstance(agent, MemoryAgent):
        raise HTTPException(503, "the memory agent is not running")
    return agent


@app.get("/api/memory", dependencies=guarded)
async def memory_status() -> dict[str, Any]:
    from helios.memory import detect_obsidian_vault

    agent = _memory()
    return {
        "vault": agent.vault.stats(),
        "index": agent.index.stats(),
        "semanticSearch": agent._embedding_available,
        "obsidianDetected": str(detect_obsidian_vault() or "") or None,
        "config": Settings.load().memory.model_dump(),
    }


@app.get("/api/memory/search", dependencies=guarded)
async def memory_search(q: str, limit: int = 8, private: bool = True) -> dict[str, Any]:
    hits = await _memory().recall(q, limit=limit, include_private=private)
    return {"hits": [h.to_json() for h in hits]}


class RememberBody(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    body: str = Field(min_length=1)
    type: str = "fact"
    privacy: str = "normal"
    tags: list[str] = Field(default_factory=list)
    append: bool = False


@app.post("/api/memory", dependencies=guarded)
async def remember(body: RememberBody) -> dict[str, Any]:
    if body.privacy not in {"normal", "private"}:
        raise HTTPException(400, "privacy must be 'normal' or 'private'")
    note = await _memory().remember(
        title=body.title,
        body=body.body,
        note_type=body.type,  # type: ignore[arg-type]
        privacy=body.privacy,
        tags=body.tags,
        append=body.append,
    )
    return {"ok": True, "note": note.to_json()}


@app.delete("/api/memory/{note_id}", dependencies=guarded)
async def forget(note_id: str) -> dict[str, Any]:
    return {"ok": await _memory().forget(note_id)}


@app.get("/api/memory/graph", dependencies=guarded)
async def memory_graph(title: str) -> dict[str, Any]:
    return _memory().index.neighbours(title)


class VaultBody(BaseModel):
    vault_path: str | None = None
    remember_conversations: bool | None = None


@app.put("/api/memory/vault", dependencies=guarded)
async def set_vault(body: VaultBody) -> dict[str, Any]:
    from pathlib import Path

    settings = Settings.load()
    if body.vault_path is not None:
        candidate = Path(body.vault_path).expanduser()
        if candidate.exists() and not candidate.is_dir():
            raise HTTPException(400, "vault path must be a folder")
        settings.memory.vault_path = str(candidate) or None
    if body.remember_conversations is not None:
        settings.memory.remember_conversations = body.remember_conversations
    settings.save()

    # Restart the agent so it picks up the new vault and rebuilds its index.
    agent = orchestrator.agents.get("memory")
    if agent is not None:
        await agent.stop()
        agent.settings = settings  # type: ignore[attr-defined]
        await agent.start()

    return {"ok": True, "vault": _memory().vault.stats()}


# ---- permissions ----------------------------------------------------------


@app.get("/api/permissions", dependencies=guarded)
async def permissions() -> dict[str, Any]:
    settings = Settings.load()
    return {
        "policy": settings.permissions.policy,
        "alwaysConfirm": settings.permissions.always_confirm,
        "pending": engine.pending(),
        "undoable": engine.undoable(),
        "levels": [
            {
                "level": int(level),
                "label": level.label,
                "capabilities": [
                    {
                        "id": c.id,
                        "summary": c.summary,
                        "reversible": c.reversible,
                    }
                    for c in caps
                ],
            }
            for level, caps in by_level().items()
        ],
    }


class AnswerBody(BaseModel):
    answer: str = Field(min_length=1, max_length=2000)


@app.post("/api/questions/{question_id}", dependencies=guarded)
async def answer_question(question_id: str, body: AnswerBody) -> dict[str, Any]:
    from helios.interaction import interaction

    if not interaction.answer(question_id, body.answer):
        raise HTTPException(404, "no question is waiting on that id")
    return {"ok": True}


class ResolveBody(BaseModel):
    approved: bool


@app.post("/api/permissions/{request_id}", dependencies=guarded)
async def resolve_permission(request_id: str, body: ResolveBody) -> dict[str, Any]:
    if not engine.resolve(request_id, body.approved):
        raise HTTPException(404, "no pending request with that id")
    return {"ok": True}


class PolicyBody(BaseModel):
    policy: dict[str, str]


@app.put("/api/permissions/policy", dependencies=guarded)
async def set_policy(body: PolicyBody) -> dict[str, Any]:
    settings = Settings.load()
    for key, value in body.policy.items():
        if key not in {"0", "1", "2", "3", "4"} or value not in {"allow", "prompt", "deny"}:
            raise HTTPException(400, f"invalid policy entry {key}={value}")
        # Levels 3 and 4 always confirm. Accepting "allow" here would be a lie.
        if int(key) in settings.permissions.always_confirm and value == "allow":
            raise HTTPException(
                400,
                f"level {key} ({Level(int(key)).label}) always requires confirmation",
            )
        settings.permissions.policy[key] = value
    settings.save()
    engine.settings = settings
    return {"ok": True, "policy": settings.permissions.policy}


@app.post("/api/undo", dependencies=guarded)
async def undo() -> dict[str, Any]:
    summary = await engine.undo_last()
    if summary is None:
        return {"ok": False, "detail": "nothing to undo"}
    return {"ok": True, "undone": summary}


# ---- audit ----------------------------------------------------------------


@app.get("/api/audit", dependencies=guarded)
async def get_audit(limit: int = 200) -> dict[str, Any]:
    ok, broken = audit_log.verify()
    return {"records": audit_log.read(limit), "intact": ok, "brokenAt": broken}


# ---- websocket ------------------------------------------------------------


@app.websocket("/ws")
async def websocket(ws: WebSocket) -> None:
    """Live event stream. Same token, passed as a query parameter."""
    token = ws.query_params.get("token")
    if not token or not secrets.compare_digest(token, TOKEN):
        await ws.close(code=4401, reason="invalid token")
        return

    await ws.accept()
    queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=512)

    async def forward(event: Event) -> None:
        try:
            queue.put_nowait(event.to_json())
        except asyncio.QueueFull:
            pass  # a slow client must not stall the bus

    unsubscribe = bus.subscribe("*", forward, name="websocket")

    try:
        await ws.send_json({"topic": "hello", "payload": orchestrator.snapshot()})
        while True:
            event = await queue.get()
            if ws.client_state is not WebSocketState.CONNECTED:
                break
            await ws.send_json(event)
    except WebSocketDisconnect:
        pass
    except RuntimeError as exc:
        # Starlette raises a bare RuntimeError — not WebSocketDisconnect — when the
        # socket was closed underneath us between `queue.get()` and the send. That is
        # what a HUD refresh or a reconnecting overlay looks like from here: routine,
        # and not worth an ERROR traceback that buries the faults that do matter.
        if "close" not in str(exc).lower() and "disconnect" not in str(exc).lower():
            raise
        log.debug("websocket went away mid-send: %s", exc)
    except Exception:
        log.exception("websocket closed unexpectedly")
    finally:
        unsubscribe()


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception) -> JSONResponse:
    log.exception("unhandled error on %s", request.url.path)
    return JSONResponse(status_code=500, content={"detail": str(exc)})


def encode_audio(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")
