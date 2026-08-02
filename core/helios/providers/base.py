"""Provider adapters.

One shared request/response shape, five adapters behind it. `OpenAIAdapter` covers most
of the catalog; the others exist because those APIs genuinely differ in wire format.

Adapters do transport only. They do not decide *which* provider to use — that is the
router's job, and keeping the two apart is what lets the privacy tier be enforced in
exactly one place.
"""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

import httpx

from helios.providers.catalog import ProviderSpec

log = logging.getLogger(__name__)

DEFAULT_TIMEOUT = httpx.Timeout(120.0, connect=10.0)


class ProviderError(Exception):
    def __init__(self, provider: str, message: str, status: int | None = None) -> None:
        super().__init__(f"{provider}: {message}")
        self.provider = provider
        self.status = status

    @classmethod
    def from_transport(cls, provider: str, exc: Exception) -> ProviderError:
        """Turn a raw transport failure into something a caller can catch and show.

        A connected-but-unreachable endpoint is the single most common failure here —
        the local server was never started, or the machine is offline. Leaking
        httpx.ConnectError past this boundary means every caller has to know about
        httpx, and the user gets a 500 instead of a sentence telling them what to do.
        """
        if isinstance(exc, httpx.ConnectError):
            return cls(provider, "unreachable — is the server running?")
        if isinstance(exc, httpx.TimeoutException):
            return cls(provider, "timed out")
        return cls(provider, f"{exc.__class__.__name__}: {exc}")


@dataclass(slots=True)
class Message:
    role: str  # system | user | assistant | tool
    content: str
    images: list[str] = field(default_factory=list)  # base64 data URLs


@dataclass(slots=True)
class ChatRequest:
    messages: list[Message]
    model: str
    temperature: float = 0.7
    max_tokens: int = 2048
    system: str | None = None
    tools: list[dict[str, Any]] | None = None
    stream: bool = True


@dataclass(slots=True)
class ToolCall:
    """A structured call the model made, already parsed.

    Native tool calling is far more reliable than asking a model to hand-write JSON in
    prose — smaller models routinely answer in whatever tool format they were trained
    on instead of the one the prompt asked for. Adapters normalise all of that to this.
    """

    id: str
    name: str
    arguments: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class ChatChunk:
    delta: str = ""
    done: bool = False
    finish_reason: str | None = None
    usage: dict[str, int] | None = None
    tool_calls: list[ToolCall] = field(default_factory=list)


@dataclass(slots=True)
class ModelInfo:
    id: str
    provider: str
    name: str | None = None
    context: int | None = None


class Adapter:
    """Base adapter. Subclasses override the wire-format specifics."""

    def __init__(
        self,
        spec: ProviderSpec,
        api_key: str | None,
        base_url: str | None = None,
        extra: dict[str, Any] | None = None,
    ) -> None:
        self.spec = spec
        self.api_key = api_key
        self.extra = extra or {}
        self.base_url = (base_url or self._template_url()).rstrip("/")

    def _template_url(self) -> str:
        url = self.spec.base_url
        for key, value in self.extra.items():
            url = url.replace("{" + key + "}", str(value))
        return url

    def headers(self) -> dict[str, str]:
        return {"Content-Type": "application/json"}

    async def chat(self, request: ChatRequest) -> AsyncIterator[ChatChunk]:
        raise NotImplementedError
        yield  # pragma: no cover — makes this an async generator for typing

    async def complete(self, request: ChatRequest) -> str:
        """Convenience: drain a stream into one string."""
        parts: list[str] = []
        async for chunk in self.chat(request):
            parts.append(chunk.delta)
        return "".join(parts)

    async def embed(self, texts: list[str], model: str) -> list[list[float]]:
        raise NotImplementedError(f"{self.spec.id} does not support embeddings")

    async def list_models(self) -> list[ModelInfo]:
        return []

    async def health(self) -> tuple[bool, str]:
        """Cheap reachability + auth check. Used by `providers test` and the UI."""
        try:
            models = await self.list_models()
        except ProviderError as exc:
            return False, str(exc)
        except httpx.HTTPError as exc:
            return False, f"unreachable: {exc.__class__.__name__}"
        if models:
            return True, f"{len(models)} models available"
        return True, "reachable"


# --------------------------------------------------------------------------


class OpenAIAdapter(Adapter):
    """Covers every provider in the catalog with adapter='openai'."""

    def headers(self) -> dict[str, str]:
        h = super().headers()
        if self.api_key:
            h["Authorization"] = f"Bearer {self.api_key}"
        if self.spec.id == "openrouter":
            # OpenRouter attributes traffic by these; harmless elsewhere but scoped.
            h["HTTP-Referer"] = "https://github.com/helios-os/helios"
            h["X-Title"] = "HELIOS"
        if self.spec.id == "azure_openai":
            h.pop("Authorization", None)
            h["api-key"] = self.api_key or ""
        return h

    def _payload(self, request: ChatRequest) -> dict[str, Any]:
        messages: list[dict[str, Any]] = []
        if request.system:
            messages.append({"role": "system", "content": request.system})
        for m in request.messages:
            if m.images:
                content: list[dict[str, Any]] = [{"type": "text", "text": m.content}]
                content += [
                    {"type": "image_url", "image_url": {"url": img}} for img in m.images
                ]
                messages.append({"role": m.role, "content": content})
            else:
                messages.append({"role": m.role, "content": m.content})

        payload: dict[str, Any] = {
            "model": request.model,
            "messages": messages,
            "temperature": request.temperature,
            "max_tokens": request.max_tokens,
            "stream": request.stream,
        }
        if request.tools:
            payload["tools"] = request.tools
        return payload

    async def chat(self, request: ChatRequest) -> AsyncIterator[ChatChunk]:
        url = f"{self.base_url}/chat/completions"
        payload = self._payload(request)

        async with httpx.AsyncClient(timeout=DEFAULT_TIMEOUT) as client:
            if not request.stream:
                resp = await client.post(url, headers=self.headers(), json=payload)
                _raise_for_status(self.spec.id, resp)
                data = resp.json()
                choice = data["choices"][0]
                yield ChatChunk(
                    delta=choice["message"].get("content") or "",
                    done=True,
                    finish_reason=choice.get("finish_reason"),
                    usage=data.get("usage"),
                    tool_calls=_parse_openai_tool_calls(
                        choice["message"].get("tool_calls") or []
                    ),
                )
                return

            # Tool call arguments arrive as string fragments spread across many deltas,
            # keyed by index. Accumulate and parse once at the end.
            partial: dict[int, dict[str, str]] = {}

            async with client.stream(
                "POST", url, headers=self.headers(), json=payload
            ) as resp:
                if resp.status_code >= 400:
                    await resp.aread()
                    _raise_for_status(self.spec.id, resp)
                async for line in resp.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    body = line[5:].strip()
                    if body == "[DONE]":
                        yield ChatChunk(done=True, tool_calls=_assemble(partial))
                        return
                    try:
                        data = json.loads(body)
                    except json.JSONDecodeError:
                        continue
                    choices = data.get("choices") or []
                    if not choices:
                        continue

                    delta_obj = choices[0].get("delta", {})
                    for fragment in delta_obj.get("tool_calls") or []:
                        slot = partial.setdefault(
                            fragment.get("index", 0), {"id": "", "name": "", "arguments": ""}
                        )
                        if fragment.get("id"):
                            slot["id"] = fragment["id"]
                        function = fragment.get("function") or {}
                        if function.get("name"):
                            slot["name"] = function["name"]
                        if function.get("arguments"):
                            slot["arguments"] += function["arguments"]

                    delta = delta_obj.get("content") or ""
                    finish = choices[0].get("finish_reason")
                    if delta or finish:
                        yield ChatChunk(
                            delta=delta,
                            finish_reason=finish,
                            tool_calls=_assemble(partial) if finish else [],
                        )

    async def embed(self, texts: list[str], model: str) -> list[list[float]]:
        async with httpx.AsyncClient(timeout=DEFAULT_TIMEOUT) as client:
            resp = await client.post(
                f"{self.base_url}/embeddings",
                headers=self.headers(),
                json={"model": model, "input": texts},
            )
            _raise_for_status(self.spec.id, resp)
            return [item["embedding"] for item in resp.json()["data"]]

    async def list_models(self) -> list[ModelInfo]:
        if self.spec.models_path is None:
            return _fallback_models(self.spec)
        async with httpx.AsyncClient(timeout=httpx.Timeout(15.0)) as client:
            resp = await client.get(
                f"{self.base_url}{self.spec.models_path}", headers=self.headers()
            )
            _raise_for_status(self.spec.id, resp)
            data = resp.json()
        items = data.get("data", data if isinstance(data, list) else [])
        return [
            ModelInfo(
                id=str(m.get("id") or m.get("name")),
                provider=self.spec.id,
                name=m.get("name") or m.get("id"),
                context=m.get("context_length") or m.get("context_window"),
            )
            for m in items
            if isinstance(m, dict) and (m.get("id") or m.get("name"))
        ]


class AnthropicAdapter(Adapter):
    def headers(self) -> dict[str, str]:
        h = super().headers()
        h["x-api-key"] = self.api_key or ""
        h["anthropic-version"] = "2023-06-01"
        return h

    async def chat(self, request: ChatRequest) -> AsyncIterator[ChatChunk]:
        messages = []
        for m in request.messages:
            if m.role == "system":
                continue
            if m.images:
                content: list[dict[str, Any]] = [{"type": "text", "text": m.content}]
                for img in m.images:
                    media_type, _, b64 = img.partition(";base64,")
                    content.append(
                        {
                            "type": "image",
                            "source": {
                                "type": "base64",
                                "media_type": media_type.removeprefix("data:"),
                                "data": b64,
                            },
                        }
                    )
                messages.append({"role": m.role, "content": content})
            else:
                messages.append({"role": m.role, "content": m.content})

        payload: dict[str, Any] = {
            "model": request.model,
            "messages": messages,
            "max_tokens": request.max_tokens,
            "temperature": request.temperature,
            "stream": request.stream,
        }
        system = request.system or next(
            (m.content for m in request.messages if m.role == "system"), None
        )
        if system:
            payload["system"] = system
        if request.tools:
            payload["tools"] = request.tools

        url = f"{self.base_url}/messages"
        partial: dict[int, dict[str, str]] = {}

        async with httpx.AsyncClient(timeout=DEFAULT_TIMEOUT) as client:
            if not request.stream:
                resp = await client.post(url, headers=self.headers(), json=payload)
                _raise_for_status(self.spec.id, resp)
                data = resp.json()
                blocks = data.get("content", [])
                text = "".join(b.get("text", "") for b in blocks if b.get("type") == "text")
                yield ChatChunk(
                    delta=text,
                    done=True,
                    finish_reason=data.get("stop_reason"),
                    usage=data.get("usage"),
                    tool_calls=[
                        ToolCall(
                            id=b.get("id", b.get("name", "")),
                            name=b["name"],
                            arguments=b.get("input") or {},
                        )
                        for b in blocks
                        if b.get("type") == "tool_use" and b.get("name")
                    ],
                )
                return

            async with client.stream("POST", url, headers=self.headers(), json=payload) as resp:
                if resp.status_code >= 400:
                    await resp.aread()
                    _raise_for_status(self.spec.id, resp)
                async for line in resp.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    try:
                        event = json.loads(line[5:].strip())
                    except json.JSONDecodeError:
                        continue
                    etype = event.get("type")
                    if etype == "content_block_start":
                        block = event.get("content_block") or {}
                        if block.get("type") == "tool_use":
                            partial[event.get("index", 0)] = {
                                "id": block.get("id", ""),
                                "name": block.get("name", ""),
                                "arguments": "",
                            }
                    elif etype == "content_block_delta":
                        delta = event.get("delta", {})
                        if delta.get("type") == "text_delta":
                            yield ChatChunk(delta=delta.get("text", ""))
                        elif delta.get("type") == "input_json_delta":
                            slot = partial.get(event.get("index", 0))
                            if slot is not None:
                                slot["arguments"] += delta.get("partial_json", "")
                    elif etype == "message_delta":
                        yield ChatChunk(
                            finish_reason=event.get("delta", {}).get("stop_reason"),
                            usage=event.get("usage"),
                            tool_calls=_assemble(partial),
                        )
                    elif etype == "message_stop":
                        yield ChatChunk(done=True, tool_calls=_assemble(partial))
                        return

    async def list_models(self) -> list[ModelInfo]:
        async with httpx.AsyncClient(timeout=httpx.Timeout(15.0)) as client:
            resp = await client.get(f"{self.base_url}/models", headers=self.headers())
            _raise_for_status(self.spec.id, resp)
            return [
                ModelInfo(id=m["id"], provider=self.spec.id, name=m.get("display_name"))
                for m in resp.json().get("data", [])
            ]


class GeminiAdapter(Adapter):
    def headers(self) -> dict[str, str]:
        h = super().headers()
        h["x-goog-api-key"] = self.api_key or ""
        return h

    async def chat(self, request: ChatRequest) -> AsyncIterator[ChatChunk]:
        contents = []
        for m in request.messages:
            if m.role == "system":
                continue
            parts: list[dict[str, Any]] = [{"text": m.content}]
            for img in m.images:
                media_type, _, b64 = img.partition(";base64,")
                parts.append(
                    {
                        "inline_data": {
                            "mime_type": media_type.removeprefix("data:"),
                            "data": b64,
                        }
                    }
                )
            contents.append(
                {"role": "model" if m.role == "assistant" else "user", "parts": parts}
            )

        payload: dict[str, Any] = {
            "contents": contents,
            "generationConfig": {
                "temperature": request.temperature,
                "maxOutputTokens": request.max_tokens,
            },
        }
        system = request.system or next(
            (m.content for m in request.messages if m.role == "system"), None
        )
        if system:
            payload["systemInstruction"] = {"parts": [{"text": system}]}

        verb = "streamGenerateContent" if request.stream else "generateContent"
        url = f"{self.base_url}/models/{request.model}:{verb}"
        if request.stream:
            url += "?alt=sse"

        async with httpx.AsyncClient(timeout=DEFAULT_TIMEOUT) as client:
            if not request.stream:
                resp = await client.post(url, headers=self.headers(), json=payload)
                _raise_for_status(self.spec.id, resp)
                data = resp.json()
                text = "".join(
                    p.get("text", "")
                    for p in data["candidates"][0]["content"].get("parts", [])
                )
                yield ChatChunk(delta=text, done=True)
                return

            async with client.stream("POST", url, headers=self.headers(), json=payload) as resp:
                if resp.status_code >= 400:
                    await resp.aread()
                    _raise_for_status(self.spec.id, resp)
                async for line in resp.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    try:
                        data = json.loads(line[5:].strip())
                    except json.JSONDecodeError:
                        continue
                    for candidate in data.get("candidates", []):
                        for part in candidate.get("content", {}).get("parts", []):
                            if part.get("text"):
                                yield ChatChunk(delta=part["text"])
                        if candidate.get("finishReason"):
                            yield ChatChunk(finish_reason=candidate["finishReason"])
                yield ChatChunk(done=True)

    async def embed(self, texts: list[str], model: str) -> list[list[float]]:
        out: list[list[float]] = []
        async with httpx.AsyncClient(timeout=DEFAULT_TIMEOUT) as client:
            for text in texts:
                resp = await client.post(
                    f"{self.base_url}/models/{model}:embedContent",
                    headers=self.headers(),
                    json={"content": {"parts": [{"text": text}]}},
                )
                _raise_for_status(self.spec.id, resp)
                out.append(resp.json()["embedding"]["values"])
        return out

    async def list_models(self) -> list[ModelInfo]:
        if self.spec.models_path is None:
            return _fallback_models(self.spec)
        async with httpx.AsyncClient(timeout=httpx.Timeout(15.0)) as client:
            resp = await client.get(f"{self.base_url}/models", headers=self.headers())
            _raise_for_status(self.spec.id, resp)
            return [
                ModelInfo(
                    id=m["name"].removeprefix("models/"),
                    provider=self.spec.id,
                    name=m.get("displayName"),
                    context=m.get("inputTokenLimit"),
                )
                for m in resp.json().get("models", [])
            ]


class CohereAdapter(Adapter):
    def headers(self) -> dict[str, str]:
        h = super().headers()
        h["Authorization"] = f"Bearer {self.api_key or ''}"
        return h

    async def chat(self, request: ChatRequest) -> AsyncIterator[ChatChunk]:
        messages = []
        if request.system:
            messages.append({"role": "system", "content": request.system})
        messages += [{"role": m.role, "content": m.content} for m in request.messages]

        payload = {
            "model": request.model,
            "messages": messages,
            "temperature": request.temperature,
            "max_tokens": request.max_tokens,
            "stream": request.stream,
        }
        url = f"{self.base_url}/chat"

        async with httpx.AsyncClient(timeout=DEFAULT_TIMEOUT) as client:
            if not request.stream:
                resp = await client.post(url, headers=self.headers(), json=payload)
                _raise_for_status(self.spec.id, resp)
                data = resp.json()
                text = "".join(
                    b.get("text", "") for b in data["message"].get("content", [])
                )
                yield ChatChunk(delta=text, done=True)
                return

            async with client.stream("POST", url, headers=self.headers(), json=payload) as resp:
                if resp.status_code >= 400:
                    await resp.aread()
                    _raise_for_status(self.spec.id, resp)
                async for line in resp.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    try:
                        event = json.loads(line[5:].strip())
                    except json.JSONDecodeError:
                        continue
                    if event.get("type") == "content-delta":
                        text = (
                            event.get("delta", {})
                            .get("message", {})
                            .get("content", {})
                            .get("text", "")
                        )
                        if text:
                            yield ChatChunk(delta=text)
                    elif event.get("type") == "message-end":
                        yield ChatChunk(done=True)
                        return

    async def embed(self, texts: list[str], model: str) -> list[list[float]]:
        async with httpx.AsyncClient(timeout=DEFAULT_TIMEOUT) as client:
            resp = await client.post(
                f"{self.base_url}/embed",
                headers=self.headers(),
                json={
                    "model": model,
                    "texts": texts,
                    "input_type": "search_document",
                    "embedding_types": ["float"],
                },
            )
            _raise_for_status(self.spec.id, resp)
            return resp.json()["embeddings"]["float"]

    async def list_models(self) -> list[ModelInfo]:
        async with httpx.AsyncClient(timeout=httpx.Timeout(15.0)) as client:
            resp = await client.get(f"{self.base_url}/models", headers=self.headers())
            _raise_for_status(self.spec.id, resp)
            return [
                ModelInfo(
                    id=m["name"],
                    provider=self.spec.id,
                    context=m.get("context_length"),
                )
                for m in resp.json().get("models", [])
            ]


class BedrockAdapter(Adapter):
    """AWS Bedrock via the Converse API.

    Delegates SigV4 signing and the credential chain to boto3 rather than hand-rolling
    request signing — an area where being subtly wrong is worse than a dependency.
    """

    def _client(self) -> Any:
        try:
            import boto3
        except ImportError as exc:  # pragma: no cover
            raise ProviderError(
                self.spec.id, "AWS Bedrock needs boto3 — run `pip install boto3`"
            ) from exc
        return boto3.client(
            "bedrock-runtime",
            region_name=self.extra.get("region", "us-east-1"),
            aws_access_key_id=self.extra.get("access_key_id") or None,
            aws_secret_access_key=self.api_key or None,
            aws_session_token=self.extra.get("session_token") or None,
        )

    async def chat(self, request: ChatRequest) -> AsyncIterator[ChatChunk]:
        import asyncio

        messages = [
            {"role": m.role, "content": [{"text": m.content}]}
            for m in request.messages
            if m.role != "system"
        ]
        kwargs: dict[str, Any] = {
            "modelId": request.model,
            "messages": messages,
            "inferenceConfig": {
                "temperature": request.temperature,
                "maxTokens": request.max_tokens,
            },
        }
        system = request.system or next(
            (m.content for m in request.messages if m.role == "system"), None
        )
        if system:
            kwargs["system"] = [{"text": system}]

        # boto3 is synchronous; keep it off the event loop.
        def _run() -> list[str]:
            client = self._client()
            resp = client.converse_stream(**kwargs)
            out: list[str] = []
            for event in resp["stream"]:
                if "contentBlockDelta" in event:
                    out.append(event["contentBlockDelta"]["delta"].get("text", ""))
            return out

        try:
            parts = await asyncio.to_thread(_run)
        except ProviderError:
            raise
        except Exception as exc:
            raise ProviderError(self.spec.id, str(exc)) from exc

        for part in parts:
            if part:
                yield ChatChunk(delta=part)
        yield ChatChunk(done=True)

    async def list_models(self) -> list[ModelInfo]:
        return _fallback_models(self.spec)

    async def health(self) -> tuple[bool, str]:
        if not self.extra.get("region"):
            return False, "region not configured"
        return True, "configured (models resolved at call time)"


ADAPTERS: dict[str, type[Adapter]] = {
    "openai": OpenAIAdapter,
    "anthropic": AnthropicAdapter,
    "gemini": GeminiAdapter,
    "cohere": CohereAdapter,
    "bedrock": BedrockAdapter,
}


def build(
    spec: ProviderSpec,
    api_key: str | None,
    base_url: str | None = None,
    extra: dict[str, Any] | None = None,
) -> Adapter:
    return ADAPTERS[spec.adapter](spec, api_key, base_url, extra)


# --------------------------------------------------------------------------


def _assemble(partial: dict[int, dict[str, str]]) -> list[ToolCall]:
    calls = []
    for index in sorted(partial):
        slot = partial[index]
        if not slot["name"]:
            continue
        calls.append(
            ToolCall(
                id=slot["id"] or f"call_{index}",
                name=slot["name"],
                arguments=_loads(slot["arguments"]),
            )
        )
    return calls


def _parse_openai_tool_calls(raw: list[dict[str, Any]]) -> list[ToolCall]:
    calls = []
    for item in raw:
        function = item.get("function") or {}
        if not function.get("name"):
            continue
        calls.append(
            ToolCall(
                id=item.get("id") or function["name"],
                name=function["name"],
                arguments=_loads(function.get("arguments") or "{}"),
            )
        )
    return calls


def _loads(raw: str) -> dict[str, Any]:
    """Tool arguments should be a JSON object; a malformed one becomes empty, not fatal."""
    try:
        parsed = json.loads(raw or "{}")
    except json.JSONDecodeError:
        log.debug("could not parse tool arguments: %r", raw[:200])
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _fallback_models(spec: ProviderSpec) -> list[ModelInfo]:
    """Providers with no listing endpoint still expose their configured default."""
    if spec.default_model:
        return [ModelInfo(id=spec.default_model, provider=spec.id)]
    return []


def _raise_for_status(provider: str, resp: httpx.Response) -> None:
    if resp.status_code < 400:
        return
    detail = ""
    try:
        body = resp.json()
        if isinstance(body, dict):
            err = body.get("error", body)
            detail = err.get("message", "") if isinstance(err, dict) else str(err)
    except Exception:
        detail = (resp.text or "")[:300]
    hint = {
        401: "check the API key",
        403: "key rejected — check permissions or billing",
        404: "endpoint or model not found",
        429: "rate limited",
    }.get(resp.status_code, "")
    message = " — ".join(x for x in (f"HTTP {resp.status_code}", detail or hint) if x)
    raise ProviderError(provider, message, resp.status_code)
