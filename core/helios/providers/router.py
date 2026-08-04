"""The model router.

Picks which connected provider handles a piece of work, and is the single place the
privacy tier is enforced. If a caller marks a request `private`, the router will not
hand it to a tier-2 provider — there is no flag, override, or fallback that lets it.
That guarantee is only worth something if it lives in exactly one function, so it does.

Selection order for a task class:
  1. an explicit pin in settings.routing (e.g. code = "ollama:qwen2.5-coder")
  2. the enabled provider with the right capability, lowest privacy tier first
     when `prefer_local` is on, otherwise catalog order
  3. nothing -> RouterError with a message that names what to connect
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any, Literal

from helios.bus import bus
from helios.config import Settings, get_secret, has_secret
from helios.providers import catalog
from helios.providers.base import (
    Adapter,
    ChatChunk,
    ChatRequest,
    Message,
    ModelInfo,
    ProviderError,
    build,
)
from helios.providers.catalog import CHAT, EMBED, REASON, TOOLS, VISION, ProviderSpec

log = logging.getLogger(__name__)

TaskClass = Literal["conversation", "reasoning", "code", "vision", "embedding", "fast"]

# What each task class needs from a provider, and which providers suit it best.
TASK_REQUIREMENTS: dict[str, set[str]] = {
    "conversation": {CHAT},
    "reasoning": {CHAT, REASON},
    "code": {CHAT, TOOLS},
    "vision": {CHAT, VISION},
    "embedding": {EMBED},
    "fast": {CHAT},
}

# Nudges applied when nothing is pinned — a hint, never a hard requirement.
TASK_PREFERENCES: dict[str, list[str]] = {
    "reasoning": ["anthropic", "openai", "deepseek", "openrouter", "gemini"],
    "code": ["anthropic", "openai", "deepseek", "ollama", "openrouter"],
    "vision": ["gemini", "openai", "anthropic", "ollama"],
    "fast": ["groq", "cerebras", "ollama", "gemini"],
    "embedding": ["ollama", "tei", "openai", "voyage"],
}


class RouterError(Exception):
    pass


@dataclass(slots=True)
class Connection:
    spec: ProviderSpec
    enabled: bool
    configured: bool  # key present (or none needed) and required extras filled
    base_url: str
    default_model: str | None
    extra: dict[str, Any]

    @property
    def id(self) -> str:
        return self.spec.id

    @property
    def usable(self) -> bool:
        return self.enabled and self.configured


@dataclass(slots=True)
class Route:
    provider: str
    model: str
    tier: int
    task: str
    reason: str


class ModelRouter:
    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or Settings.load()
        self._model_cache: dict[str, list[ModelInfo]] = {}

    def reload(self, settings: Settings | None = None) -> None:
        self.settings = settings or Settings.load()
        self._model_cache.clear()

    # ---- connections ------------------------------------------------------

    def connection(self, provider_id: str) -> Connection | None:
        spec = catalog.get(provider_id)
        if spec is None:
            return None

        from helios import env

        cfg = self.settings.providers.get(provider_id)
        extra = dict(cfg.extra) if cfg else {}
        configured = (not spec.needs_key or has_secret(provider_id)) and all(
            extra.get(k) for k in spec.requires
        )

        # A provider named in HELIOS_ENABLE, or one whose key is in the environment,
        # is on without anyone having to click through the settings screen.
        from_env = provider_id in env.enabled_providers()
        enabled = bool(cfg and cfg.enabled) or (from_env and configured)

        return Connection(
            spec=spec,
            enabled=enabled,
            configured=configured,
            base_url=(
                env.base_url(provider_id)
                or (cfg.base_url if cfg and cfg.base_url else None)
                or spec.base_url
            ),
            default_model=(
                env.model(provider_id)
                or (cfg.default_model if cfg else None)
                or spec.default_model
            ),
            extra=extra,
        )

    def connections(self) -> list[Connection]:
        out = []
        for pid in catalog.CATALOG:
            conn = self.connection(pid)
            if conn:
                out.append(conn)
        return out

    def usable(self) -> list[Connection]:
        return [c for c in self.connections() if c.usable]

    def adapter(self, provider_id: str) -> Adapter:
        conn = self.connection(provider_id)
        if conn is None:
            raise RouterError(f"unknown provider '{provider_id}'")
        if not conn.configured:
            missing = [k for k in conn.spec.requires if not conn.extra.get(k)]
            what = ", ".join(missing) if missing else "an API key"
            raise RouterError(f"{conn.spec.name} is missing {what}")
        key = get_secret(provider_id) if conn.spec.needs_key else None
        return build(conn.spec, key, conn.base_url, conn.extra)

    # ---- routing ----------------------------------------------------------

    def _tier_ceiling(self, private: bool) -> int:
        """The hard privacy boundary. Private work never exceeds tier 0."""
        if private:
            return 0
        return self.settings.routing.max_privacy_tier

    def resolve(self, task: TaskClass, *, private: bool = False) -> Route:
        ceiling = self._tier_ceiling(private)
        required = TASK_REQUIREMENTS.get(task, {CHAT})

        from helios import env

        # An env route overrides settings.json, matching how the rest of .env behaves.
        pin = env.routes().get(task) or getattr(self.settings.routing, task, None)
        if pin:
            provider_id, _, model = pin.partition(":")
            conn = self.connection(provider_id)
            if (
                conn
                and conn.usable
                and conn.spec.tier <= ceiling
                # A pin is a preference, not a licence to route a task at a provider
                # that cannot perform it. Pinning a chat-only provider as the embedder
                # otherwise yields a route that fails on every call, which surfaces as
                # "semantic search is off" with nothing explaining why.
                and required <= conn.spec.capabilities
            ):
                return Route(
                    provider=provider_id,
                    model=model or conn.default_model or "",
                    tier=conn.spec.tier,
                    task=task,
                    reason="pinned in settings",
                )
            if conn and conn.spec.tier > ceiling:
                log.info(
                    "route %s: pinned provider %s exceeds tier ceiling %s; falling back",
                    task, provider_id, ceiling,
                )
            elif conn and conn.usable and not required <= conn.spec.capabilities:
                log.warning(
                    "route %s: pinned provider %s cannot do %s (it offers %s); falling back",
                    task,
                    provider_id,
                    ", ".join(sorted(required)),
                    ", ".join(sorted(conn.spec.capabilities)) or "nothing",
                )

        candidates = [
            c
            for c in self.usable()
            if c.spec.tier <= ceiling and required <= c.spec.capabilities
        ]
        if not candidates:
            raise RouterError(_no_provider_message(task, ceiling, private))

        preferred = TASK_PREFERENCES.get(task, [])

        def sort_key(c: Connection) -> tuple[int, int, int]:
            pref = preferred.index(c.id) if c.id in preferred else len(preferred)
            tier = c.spec.tier if self.settings.routing.prefer_local else 0
            return (tier, pref, len(c.id))

        best = min(candidates, key=sort_key)
        model = best.default_model
        if not model:
            raise RouterError(
                f"{best.spec.name} is connected but has no model selected — "
                f"pick one in Settings -> Connections"
            )
        return Route(
            provider=best.id,
            model=model,
            tier=best.spec.tier,
            task=task,
            reason="best available" + (" (local only)" if private else ""),
        )

    # ---- inference --------------------------------------------------------

    async def chat(
        self,
        messages: list[Message],
        *,
        task: TaskClass = "conversation",
        private: bool = False,
        system: str | None = None,
        temperature: float = 0.7,
        max_tokens: int = 2048,
        tools: list[dict[str, Any]] | None = None,
        correlation_id: str | None = None,
    ) -> AsyncIterator[ChatChunk]:
        route = self.resolve(task, private=private)
        adapter = self.adapter(route.provider)

        await bus.publish(
            "model.routed",
            {
                "task": task,
                "provider": route.provider,
                "model": route.model,
                "tier": route.tier,
                "private": private,
                "reason": route.reason,
            },
            source="router",
            correlation_id=correlation_id,
        )

        request = ChatRequest(
            messages=messages,
            model=route.model,
            system=system,
            temperature=temperature,
            max_tokens=max_tokens,
            tools=tools,
            stream=True,
        )
        try:
            async for chunk in adapter.chat(request):
                yield chunk
        except Exception as exc:
            # Everything leaving the router is a ProviderError, so callers never have
            # to catch transport exceptions from whichever client an adapter happens
            # to use.
            error = (
                exc
                if isinstance(exc, ProviderError)
                else ProviderError.from_transport(route.provider, exc)
            )
            await bus.publish(
                "model.failed",
                {"provider": route.provider, "model": route.model, "error": str(error)},
                source="router",
                correlation_id=correlation_id,
            )
            raise error from exc

    async def complete(self, prompt: str, **kw: Any) -> str:
        parts = [c.delta async for c in self.chat([Message("user", prompt)], **kw)]
        return "".join(parts)

    async def embed(
        self, texts: list[str], *, private: bool = False
    ) -> tuple[list[list[float]], Route]:
        route = self.resolve("embedding", private=private)
        adapter = self.adapter(route.provider)
        try:
            return await adapter.embed(texts, route.model), route
        except ProviderError:
            raise
        except Exception as exc:
            raise ProviderError.from_transport(route.provider, exc) from exc

    # ---- discovery --------------------------------------------------------

    async def list_models(self, provider_id: str, refresh: bool = False) -> list[ModelInfo]:
        if not refresh and provider_id in self._model_cache:
            return self._model_cache[provider_id]
        models = await self.adapter(provider_id).list_models()
        self._model_cache[provider_id] = models
        return models

    async def test(self, provider_id: str) -> tuple[bool, str]:
        try:
            return await self.adapter(provider_id).health()
        except RouterError as exc:
            return False, str(exc)
        except Exception as exc:  # noqa: BLE001 — surface anything to the UI verbatim
            return False, f"{exc.__class__.__name__}: {exc}"


def _no_provider_message(task: str, ceiling: int, private: bool) -> str:
    if private or ceiling == 0:
        return (
            f"no on-device provider available for '{task}'. This request is marked "
            f"private, so cloud providers are not eligible. Connect Ollama or LM Studio."
        )
    return (
        f"no connected provider can handle '{task}'. Connect one in "
        f"Settings -> Connections — Ollama for fully local, or OpenRouter for "
        f"the widest model selection from one key."
    )


router = ModelRouter()
