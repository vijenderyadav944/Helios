"""Configuration from a `.env` file.

Two reasons this exists alongside the credential store:

  - Deploying Helios on a server or in a container, where clicking through a settings
    screen is not an option.
  - Keeping keys in a file you already manage, rather than in the OS keyring.

Env-supplied keys take precedence over the keyring and are never written back to it.
That is deliberate: if you manage a key in `.env`, deleting it there must actually
remove it, not leave a copy Helios keeps using.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

log = logging.getLogger(__name__)

# Env var aliases, so the names people already have in a .env just work.
ALIASES: dict[str, tuple[str, ...]] = {
    "openai": ("OPENAI_API_KEY",),
    "anthropic": ("ANTHROPIC_API_KEY", "CLAUDE_API_KEY"),
    "openrouter": ("OPENROUTER_API_KEY",),
    "gemini": ("GEMINI_API_KEY", "GOOGLE_API_KEY"),
    "groq": ("GROQ_API_KEY",),
    "mistral": ("MISTRAL_API_KEY",),
    "deepseek": ("DEEPSEEK_API_KEY",),
    "xai": ("XAI_API_KEY", "GROK_API_KEY"),
    "cohere": ("COHERE_API_KEY", "CO_API_KEY"),
    "together": ("TOGETHER_API_KEY",),
    "fireworks": ("FIREWORKS_API_KEY",),
    "perplexity": ("PERPLEXITY_API_KEY",),
    "cerebras": ("CEREBRAS_API_KEY",),
    "sambanova": ("SAMBANOVA_API_KEY",),
    "nebius": ("NEBIUS_API_KEY",),
    "hyperbolic": ("HYPERBOLIC_API_KEY",),
    "novita": ("NOVITA_API_KEY",),
    "deepinfra": ("DEEPINFRA_API_KEY",),
    "nvidia_nim": ("NVIDIA_API_KEY",),
    "moonshot": ("MOONSHOT_API_KEY",),
    "zai": ("ZAI_API_KEY", "ZHIPU_API_KEY"),
    "dashscope": ("DASHSCOPE_API_KEY",),
    "ai21": ("AI21_API_KEY",),
    "baseten": ("BASETEN_API_KEY",),
    "github_models": ("GITHUB_TOKEN",),
    "ollama_cloud": ("OLLAMA_API_KEY",),
    "voyage": ("VOYAGE_API_KEY",),
    "jina": ("JINA_API_KEY",),
    "azure_openai": ("AZURE_OPENAI_API_KEY",),
    "bedrock": ("AWS_SECRET_ACCESS_KEY",),
    "vertex": ("GOOGLE_APPLICATION_CREDENTIALS",),
    # Voice engines reuse the same entries where the vendor is the same.
    "deepgram": ("DEEPGRAM_API_KEY",),
    "elevenlabs": ("ELEVENLABS_API_KEY", "ELEVEN_API_KEY"),
    "azure_speech": ("AZURE_SPEECH_KEY",),
}

_loaded: list[Path] = []


def search_paths() -> list[Path]:
    """Where a `.env` may live, nearest first."""
    from helios.config import data_dir

    here = Path(__file__).resolve()
    # helios/env.py -> helios -> core -> repo root
    repo_root = here.parent.parent.parent
    return [
        Path.cwd() / ".env",
        repo_root / ".env",
        repo_root / "core" / ".env",
        data_dir() / ".env",
    ]


def load(override: bool = False) -> list[Path]:
    """Read every `.env` we can find into the process environment.

    Real environment variables win by default — a value exported in the shell or set by
    a container should not be silently replaced by a stale file.
    """
    global _loaded
    _loaded = []

    for path in search_paths():
        if not path.is_file():
            continue
        try:
            applied = _apply(path, override)
        except OSError:
            log.warning("could not read %s", path)
            continue
        if applied:
            _loaded.append(path)
            log.info("loaded %d settings from %s", applied, path)
    return _loaded


def loaded_files() -> list[Path]:
    return list(_loaded)


def _apply(path: Path, override: bool) -> int:
    count = 0
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        line = line.removeprefix("export ").strip()
        if "=" not in line:
            continue

        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip()

        # Strip matching quotes, but leave inner ones alone.
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]

        if not key:
            continue
        if key in os.environ and not override:
            continue
        os.environ[key] = value
        count += 1
    return count


# ---- provider lookups ------------------------------------------------------


def api_key(provider_id: str) -> str | None:
    """A key for this provider from the environment, if one is set."""
    names = (f"HELIOS_{provider_id.upper()}_API_KEY", *ALIASES.get(provider_id, ()))
    for name in names:
        value = os.environ.get(name)
        if value and value.strip():
            return value.strip()
    return None


def model(provider_id: str) -> str | None:
    value = os.environ.get(f"HELIOS_{provider_id.upper()}_MODEL")
    return value.strip() if value and value.strip() else None


def base_url(provider_id: str) -> str | None:
    value = os.environ.get(f"HELIOS_{provider_id.upper()}_BASE_URL")
    return value.strip() if value and value.strip() else None


def enabled_providers() -> list[str]:
    """`HELIOS_ENABLE=openrouter,ollama` turns providers on without the settings screen."""
    raw = os.environ.get("HELIOS_ENABLE", "")
    return [p.strip() for p in raw.split(",") if p.strip()]


def routes() -> dict[str, str]:
    """`HELIOS_ROUTE_CODE=ollama:qwen2.5-coder` pins a task class."""
    out: dict[str, str] = {}
    for task in ("conversation", "reasoning", "code", "vision", "embedding", "fast"):
        value = os.environ.get(f"HELIOS_ROUTE_{task.upper()}")
        if value and value.strip():
            out[task] = value.strip()
    return out


def describe() -> dict[str, object]:
    """What the environment is contributing, without revealing any values."""
    return {
        "files": [str(p) for p in _loaded],
        "providersWithKeys": sorted(
            pid for pid in ALIASES if api_key(pid)
        ),
        "enabled": enabled_providers(),
        "routes": routes(),
    }
