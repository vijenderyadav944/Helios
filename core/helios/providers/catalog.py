"""The provider catalog.

Most AI providers speak the OpenAI wire format, so they are *data* here rather than
code — a new provider is normally a ten-line entry, not a new class. Only APIs that
genuinely differ (Anthropic, Gemini, Cohere, Bedrock) get a native adapter.

Nothing in this file is enabled by default. A provider becomes usable only when the
user connects it in Settings -> Connections or via `helios providers connect`.

`tier` is the privacy tier the router enforces:
    0  on-device        — never leaves the machine
    1  self-hosted      — your own server, your own network
    2  third-party cloud
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

Adapter = Literal["openai", "anthropic", "gemini", "cohere", "bedrock"]
Auth = Literal["bearer", "x-api-key", "google", "aws", "none"]

# Capability flags used by the router when picking a provider for a task class.
CHAT = "chat"
TOOLS = "tools"
VISION = "vision"
EMBED = "embeddings"
REASON = "reasoning"


@dataclass(frozen=True, slots=True)
class ProviderSpec:
    id: str
    name: str
    adapter: Adapter
    base_url: str
    auth: Auth
    tier: int
    capabilities: frozenset[str]
    docs: str
    default_model: str | None = None
    models_path: str | None = "/models"  # None = catalog cannot list models remotely
    # Config keys the user must supply beyond an API key (Azure resource, AWS region...).
    requires: tuple[str, ...] = ()
    # Endpoint is a local default the user is expected to change.
    editable_url: bool = False
    note: str = ""

    @property
    def is_local(self) -> bool:
        return self.tier == 0

    @property
    def needs_key(self) -> bool:
        return self.auth != "none"


def _p(**kw: object) -> ProviderSpec:
    return ProviderSpec(**kw)  # type: ignore[arg-type]


# --------------------------------------------------------------------------
# Local and self-hosted — tier 0
# --------------------------------------------------------------------------

_LOCAL: list[ProviderSpec] = [
    _p(
        id="ollama",
        name="Ollama",
        adapter="openai",
        base_url="http://127.0.0.1:11434/v1",
        auth="none",
        tier=0,
        capabilities=frozenset({CHAT, TOOLS, VISION, EMBED}),
        docs="https://ollama.com",
        default_model="llama3.2",
        editable_url=True,
        note="Recommended local default. `ollama serve`, then `ollama pull llama3.2`.",
    ),
    _p(
        id="lmstudio",
        name="LM Studio",
        adapter="openai",
        base_url="http://127.0.0.1:1234/v1",
        auth="none",
        tier=0,
        capabilities=frozenset({CHAT, TOOLS, VISION, EMBED}),
        docs="https://lmstudio.ai",
        editable_url=True,
        note="Start the local server from LM Studio's Developer tab.",
    ),
    _p(
        id="llamacpp",
        name="llama.cpp",
        adapter="openai",
        base_url="http://127.0.0.1:8080/v1",
        auth="none",
        tier=0,
        capabilities=frozenset({CHAT, TOOLS, VISION, EMBED}),
        docs="https://github.com/ggml-org/llama.cpp",
        editable_url=True,
        note="`llama-server -m model.gguf`.",
    ),
    _p(
        id="vllm",
        name="vLLM",
        adapter="openai",
        base_url="http://127.0.0.1:8000/v1",
        auth="none",
        tier=0,
        capabilities=frozenset({CHAT, TOOLS, VISION, EMBED}),
        docs="https://docs.vllm.ai",
        editable_url=True,
        note="High-throughput serving. Point at a remote host to make this tier 1.",
    ),
    _p(
        id="localai",
        name="LocalAI",
        adapter="openai",
        base_url="http://127.0.0.1:8080/v1",
        auth="none",
        tier=0,
        capabilities=frozenset({CHAT, TOOLS, VISION, EMBED}),
        docs="https://localai.io",
        editable_url=True,
    ),
    _p(
        id="jan",
        name="Jan",
        adapter="openai",
        base_url="http://127.0.0.1:1337/v1",
        auth="none",
        tier=0,
        capabilities=frozenset({CHAT, TOOLS}),
        docs="https://jan.ai",
        editable_url=True,
    ),
    _p(
        id="koboldcpp",
        name="KoboldCpp",
        adapter="openai",
        base_url="http://127.0.0.1:5001/v1",
        auth="none",
        tier=0,
        capabilities=frozenset({CHAT}),
        docs="https://github.com/LostRuins/koboldcpp",
        editable_url=True,
    ),
    _p(
        id="textgen_webui",
        name="Text Generation WebUI",
        adapter="openai",
        base_url="http://127.0.0.1:5000/v1",
        auth="none",
        tier=0,
        capabilities=frozenset({CHAT}),
        docs="https://github.com/oobabooga/text-generation-webui",
        editable_url=True,
        note="Launch with --api.",
    ),
    _p(
        id="gpt4all",
        name="GPT4All",
        adapter="openai",
        base_url="http://127.0.0.1:4891/v1",
        auth="none",
        tier=0,
        capabilities=frozenset({CHAT}),
        docs="https://gpt4all.io",
        editable_url=True,
    ),
    _p(
        id="tei",
        name="Text Embeddings Inference",
        adapter="openai",
        base_url="http://127.0.0.1:8080/v1",
        auth="none",
        tier=0,
        capabilities=frozenset({EMBED}),
        docs="https://github.com/huggingface/text-embeddings-inference",
        editable_url=True,
        note="Embeddings only. Useful to keep memory indexing fully on-device.",
    ),
    _p(
        id="openai_compatible",
        name="Custom OpenAI-compatible endpoint",
        adapter="openai",
        base_url="http://127.0.0.1:8000/v1",
        auth="bearer",
        tier=1,
        capabilities=frozenset({CHAT, TOOLS, VISION, EMBED}),
        docs="",
        editable_url=True,
        note="Escape hatch: anything speaking the OpenAI format that isn't listed here.",
    ),
]

# --------------------------------------------------------------------------
# Cloud — tier 2
# --------------------------------------------------------------------------

_CLOUD: list[ProviderSpec] = [
    _p(
        id="openrouter",
        name="OpenRouter",
        adapter="openai",
        base_url="https://openrouter.ai/api/v1",
        auth="bearer",
        tier=2,
        capabilities=frozenset({CHAT, TOOLS, VISION, REASON}),
        docs="https://openrouter.ai/docs",
        default_model="anthropic/claude-sonnet-4.5",
        note="One key, hundreds of models across every major lab. Good starting point.",
    ),
    _p(
        id="openai",
        name="OpenAI",
        adapter="openai",
        base_url="https://api.openai.com/v1",
        auth="bearer",
        tier=2,
        capabilities=frozenset({CHAT, TOOLS, VISION, EMBED, REASON}),
        docs="https://platform.openai.com/docs",
        default_model="gpt-4.1",
    ),
    _p(
        id="anthropic",
        name="Anthropic",
        adapter="anthropic",
        base_url="https://api.anthropic.com/v1",
        auth="x-api-key",
        tier=2,
        capabilities=frozenset({CHAT, TOOLS, VISION, REASON}),
        docs="https://docs.anthropic.com",
        default_model="claude-sonnet-4-5",
    ),
    _p(
        id="gemini",
        name="Google Gemini",
        adapter="gemini",
        base_url="https://generativelanguage.googleapis.com/v1beta",
        auth="google",
        tier=2,
        capabilities=frozenset({CHAT, TOOLS, VISION, EMBED, REASON}),
        docs="https://ai.google.dev/docs",
        default_model="gemini-2.5-flash",
    ),
    _p(
        id="groq",
        name="Groq",
        adapter="openai",
        base_url="https://api.groq.com/openai/v1",
        auth="bearer",
        tier=2,
        capabilities=frozenset({CHAT, TOOLS, VISION}),
        docs="https://console.groq.com/docs",
        default_model="llama-3.3-70b-versatile",
        note="Very fast. Helios routes the `fast` task class here when connected.",
    ),
    _p(
        id="mistral",
        name="Mistral",
        adapter="openai",
        base_url="https://api.mistral.ai/v1",
        auth="bearer",
        tier=2,
        capabilities=frozenset({CHAT, TOOLS, VISION, EMBED}),
        docs="https://docs.mistral.ai",
        default_model="mistral-large-latest",
    ),
    _p(
        id="deepseek",
        name="DeepSeek",
        adapter="openai",
        base_url="https://api.deepseek.com/v1",
        auth="bearer",
        tier=2,
        capabilities=frozenset({CHAT, TOOLS, REASON}),
        docs="https://api-docs.deepseek.com",
        default_model="deepseek-chat",
    ),
    _p(
        id="xai",
        name="xAI",
        adapter="openai",
        base_url="https://api.x.ai/v1",
        auth="bearer",
        tier=2,
        capabilities=frozenset({CHAT, TOOLS, VISION, REASON}),
        docs="https://docs.x.ai",
        default_model="grok-4",
    ),
    _p(
        id="cohere",
        name="Cohere",
        adapter="cohere",
        base_url="https://api.cohere.com/v2",
        auth="bearer",
        tier=2,
        capabilities=frozenset({CHAT, TOOLS, EMBED}),
        docs="https://docs.cohere.com",
        default_model="command-a-03-2025",
        models_path="/models",
    ),
    _p(
        id="together",
        name="Together AI",
        adapter="openai",
        base_url="https://api.together.xyz/v1",
        auth="bearer",
        tier=2,
        capabilities=frozenset({CHAT, TOOLS, VISION, EMBED}),
        docs="https://docs.together.ai",
    ),
    _p(
        id="fireworks",
        name="Fireworks AI",
        adapter="openai",
        base_url="https://api.fireworks.ai/inference/v1",
        auth="bearer",
        tier=2,
        capabilities=frozenset({CHAT, TOOLS, VISION, EMBED}),
        docs="https://docs.fireworks.ai",
    ),
    _p(
        id="perplexity",
        name="Perplexity",
        adapter="openai",
        base_url="https://api.perplexity.ai",
        auth="bearer",
        tier=2,
        capabilities=frozenset({CHAT}),
        docs="https://docs.perplexity.ai",
        default_model="sonar-pro",
        models_path=None,
        note="Answers with live web citations. Good for the research task class.",
    ),
    _p(
        id="cerebras",
        name="Cerebras",
        adapter="openai",
        base_url="https://api.cerebras.ai/v1",
        auth="bearer",
        tier=2,
        capabilities=frozenset({CHAT, TOOLS}),
        docs="https://inference-docs.cerebras.ai",
    ),
    _p(
        id="sambanova",
        name="SambaNova",
        adapter="openai",
        base_url="https://api.sambanova.ai/v1",
        auth="bearer",
        tier=2,
        capabilities=frozenset({CHAT, TOOLS, VISION}),
        docs="https://docs.sambanova.ai",
    ),
    _p(
        id="nebius",
        name="Nebius AI Studio",
        adapter="openai",
        base_url="https://api.studio.nebius.ai/v1",
        auth="bearer",
        tier=2,
        capabilities=frozenset({CHAT, TOOLS, VISION, EMBED}),
        docs="https://docs.nebius.com/studio",
    ),
    _p(
        id="hyperbolic",
        name="Hyperbolic",
        adapter="openai",
        base_url="https://api.hyperbolic.xyz/v1",
        auth="bearer",
        tier=2,
        capabilities=frozenset({CHAT, VISION}),
        docs="https://docs.hyperbolic.xyz",
    ),
    _p(
        id="novita",
        name="Novita AI",
        adapter="openai",
        base_url="https://api.novita.ai/v3/openai",
        auth="bearer",
        tier=2,
        capabilities=frozenset({CHAT, TOOLS, VISION}),
        docs="https://novita.ai/docs",
    ),
    _p(
        id="deepinfra",
        name="DeepInfra",
        adapter="openai",
        base_url="https://api.deepinfra.com/v1/openai",
        auth="bearer",
        tier=2,
        capabilities=frozenset({CHAT, TOOLS, VISION, EMBED}),
        docs="https://deepinfra.com/docs",
    ),
    _p(
        id="nvidia_nim",
        name="NVIDIA NIM",
        adapter="openai",
        base_url="https://integrate.api.nvidia.com/v1",
        auth="bearer",
        tier=2,
        capabilities=frozenset({CHAT, TOOLS, VISION, EMBED}),
        docs="https://docs.api.nvidia.com",
    ),
    _p(
        id="moonshot",
        name="Moonshot (Kimi)",
        adapter="openai",
        base_url="https://api.moonshot.ai/v1",
        auth="bearer",
        tier=2,
        capabilities=frozenset({CHAT, TOOLS, VISION}),
        docs="https://platform.moonshot.ai/docs",
    ),
    _p(
        id="zai",
        name="Z.AI (GLM)",
        adapter="openai",
        base_url="https://api.z.ai/api/paas/v4",
        auth="bearer",
        tier=2,
        capabilities=frozenset({CHAT, TOOLS, VISION, REASON}),
        docs="https://docs.z.ai",
        models_path=None,
    ),
    _p(
        id="dashscope",
        name="Alibaba Qwen (DashScope)",
        adapter="openai",
        base_url="https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
        auth="bearer",
        tier=2,
        capabilities=frozenset({CHAT, TOOLS, VISION, EMBED, REASON}),
        docs="https://help.aliyun.com/zh/model-studio",
    ),
    _p(
        id="ai21",
        name="AI21 Labs",
        adapter="openai",
        base_url="https://api.ai21.com/studio/v1",
        auth="bearer",
        tier=2,
        capabilities=frozenset({CHAT, TOOLS}),
        docs="https://docs.ai21.com",
        models_path=None,
    ),
    _p(
        id="baseten",
        name="Baseten",
        adapter="openai",
        base_url="https://inference.baseten.co/v1",
        auth="bearer",
        tier=2,
        capabilities=frozenset({CHAT, TOOLS}),
        docs="https://docs.baseten.co",
    ),
    _p(
        id="github_models",
        name="GitHub Models",
        adapter="openai",
        base_url="https://models.github.ai/inference",
        auth="bearer",
        tier=2,
        capabilities=frozenset({CHAT, TOOLS, VISION, EMBED}),
        docs="https://docs.github.com/en/github-models",
        note="Uses a GitHub personal access token with the models:read scope.",
    ),
    _p(
        id="ollama_cloud",
        name="Ollama Cloud",
        adapter="openai",
        base_url="https://ollama.com/v1",
        auth="bearer",
        tier=2,
        capabilities=frozenset({CHAT, TOOLS, VISION}),
        docs="https://docs.ollama.com/cloud",
        note="Same models as local Ollama, run on their hardware. Tier 2, not tier 0.",
    ),
    _p(
        id="voyage",
        name="Voyage AI",
        adapter="openai",
        base_url="https://api.voyageai.com/v1",
        auth="bearer",
        tier=2,
        capabilities=frozenset({EMBED}),
        docs="https://docs.voyageai.com",
        default_model="voyage-3",
        models_path=None,
    ),
    _p(
        id="jina",
        name="Jina AI",
        adapter="openai",
        base_url="https://api.jina.ai/v1",
        auth="bearer",
        tier=2,
        capabilities=frozenset({EMBED}),
        docs="https://jina.ai/embeddings",
        models_path=None,
    ),
    _p(
        id="azure_openai",
        name="Azure OpenAI",
        adapter="openai",
        base_url="https://{resource}.openai.azure.com/openai/v1",
        auth="bearer",
        tier=2,
        capabilities=frozenset({CHAT, TOOLS, VISION, EMBED, REASON}),
        docs="https://learn.microsoft.com/azure/ai-services/openai",
        requires=("resource", "api_version"),
        editable_url=True,
        note="Set `resource` to your Azure resource name; the URL is templated from it.",
    ),
    _p(
        id="bedrock",
        name="AWS Bedrock",
        adapter="bedrock",
        base_url="https://bedrock-runtime.{region}.amazonaws.com",
        auth="aws",
        tier=2,
        capabilities=frozenset({CHAT, TOOLS, VISION, EMBED}),
        docs="https://docs.aws.amazon.com/bedrock",
        requires=("region", "access_key_id", "secret_access_key"),
        models_path=None,
        editable_url=True,
    ),
    _p(
        id="vertex",
        name="Google Vertex AI",
        adapter="gemini",
        base_url="https://{region}-aiplatform.googleapis.com/v1",
        auth="google",
        tier=2,
        capabilities=frozenset({CHAT, TOOLS, VISION, EMBED, REASON}),
        docs="https://cloud.google.com/vertex-ai/docs",
        requires=("project_id", "region"),
        models_path=None,
        editable_url=True,
    ),
]


CATALOG: dict[str, ProviderSpec] = {p.id: p for p in (*_LOCAL, *_CLOUD)}


def get(provider_id: str) -> ProviderSpec | None:
    return CATALOG.get(provider_id)


def local_providers() -> list[ProviderSpec]:
    return [p for p in CATALOG.values() if p.tier == 0]


def cloud_providers() -> list[ProviderSpec]:
    return [p for p in CATALOG.values() if p.tier == 2]


def with_capability(cap: str) -> list[ProviderSpec]:
    return [p for p in CATALOG.values() if cap in p.capabilities]
