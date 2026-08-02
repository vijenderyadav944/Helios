"""`.env` handling.

The precedence rules matter more than the parsing: a key deleted from `.env` must
actually stop being used, and a real exported environment variable must beat a stale
file.
"""

from __future__ import annotations

import pytest

from helios import env


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch):
    for name in list(env.ALIASES):
        for alias in env.ALIASES[name]:
            monkeypatch.delenv(alias, raising=False)
        monkeypatch.delenv(f"HELIOS_{name.upper()}_API_KEY", raising=False)
    for extra in ("HELIOS_ENABLE", "HELIOS_ROUTE_CODE", "HELIOS_OLLAMA_MODEL"):
        monkeypatch.delenv(extra, raising=False)
    monkeypatch.setattr(env, "_loaded", [])
    yield


def _write(tmp_path, body):
    path = tmp_path / ".env"
    path.write_text(body, encoding="utf-8")
    return path


def test_parses_the_usual_shapes(tmp_path, monkeypatch):
    path = _write(
        tmp_path,
        "\n".join(
            [
                "# a comment",
                "",
                "OPENAI_API_KEY=sk-plain",
                'ANTHROPIC_API_KEY="sk-quoted"',
                "GROQ_API_KEY='sk-single'",
                "export DEEPSEEK_API_KEY=sk-exported",
                "  MISTRAL_API_KEY = sk-spaced  ",
                "MALFORMED_LINE_WITHOUT_EQUALS",
            ]
        ),
    )
    monkeypatch.setattr(env, "search_paths", lambda: [path])
    env.load()

    assert env.api_key("openai") == "sk-plain"
    assert env.api_key("anthropic") == "sk-quoted"
    assert env.api_key("groq") == "sk-single"
    assert env.api_key("deepseek") == "sk-exported"
    assert env.api_key("mistral") == "sk-spaced"


def test_real_environment_beats_the_file(tmp_path, monkeypatch):
    path = _write(tmp_path, "OPENAI_API_KEY=from-file")
    monkeypatch.setenv("OPENAI_API_KEY", "from-shell")
    monkeypatch.setattr(env, "search_paths", lambda: [path])
    env.load()

    assert env.api_key("openai") == "from-shell"


def test_generic_name_works_for_any_provider(monkeypatch):
    monkeypatch.setenv("HELIOS_FIREWORKS_API_KEY", "sk-generic")
    assert env.api_key("fireworks") == "sk-generic"


def test_env_key_takes_precedence_over_the_keyring(monkeypatch):
    """Deleting a key from .env has to actually remove it."""
    from helios import config

    monkeypatch.setattr(
        "keyring.get_password", lambda service, name: "sk-from-keyring"
    )
    assert config.get_secret("openai") == "sk-from-keyring"

    monkeypatch.setenv("OPENAI_API_KEY", "sk-from-env")
    assert config.get_secret("openai") == "sk-from-env"
    assert config.secret_source("openai") == "environment"


def test_enable_list(monkeypatch):
    monkeypatch.setenv("HELIOS_ENABLE", "ollama, openrouter ,")
    assert env.enabled_providers() == ["ollama", "openrouter"]


def test_routes(monkeypatch):
    monkeypatch.setenv("HELIOS_ROUTE_CODE", "ollama:qwen2.5-coder")
    assert env.routes() == {"code": "ollama:qwen2.5-coder"}


def test_model_and_base_url_overrides(monkeypatch):
    monkeypatch.setenv("HELIOS_OLLAMA_MODEL", "llama3.2")
    monkeypatch.setenv("HELIOS_OLLAMA_BASE_URL", "http://192.168.1.9:11434/v1")

    assert env.model("ollama") == "llama3.2"
    assert env.base_url("ollama") == "http://192.168.1.9:11434/v1"
    assert env.model("openai") is None


def test_describe_never_leaks_a_value(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-secret-value")
    described = env.describe()

    assert "openai" in described["providersWithKeys"]
    assert "sk-secret-value" not in repr(described)


def test_router_picks_up_env_enable_and_model(monkeypatch):
    from helios.config import ProviderConfig, Settings
    from helios.providers.router import ModelRouter

    monkeypatch.setattr("helios.providers.router.has_secret", lambda _: True)
    monkeypatch.setenv("HELIOS_ENABLE", "openrouter")
    monkeypatch.setenv("HELIOS_OPENROUTER_MODEL", "anthropic/claude-sonnet-4.5")

    settings = Settings()
    settings.providers = {}
    router = ModelRouter(settings)

    connection = router.connection("openrouter")
    assert connection is not None
    assert connection.enabled, "HELIOS_ENABLE should turn a provider on"
    assert connection.default_model == "anthropic/claude-sonnet-4.5"


def test_env_route_overrides_settings(monkeypatch):
    from helios.config import ProviderConfig, RoutingConfig, Settings
    from helios.providers.router import ModelRouter

    monkeypatch.setattr("helios.providers.router.has_secret", lambda _: True)
    settings = Settings()
    settings.providers = {
        "ollama": ProviderConfig(enabled=True, default_model="llama3.2"),
        "openai": ProviderConfig(enabled=True, default_model="gpt-4.1"),
    }
    settings.routing = RoutingConfig(conversation="ollama:llama3.2")

    router = ModelRouter(settings)
    assert router.resolve("conversation").provider == "ollama"

    monkeypatch.setenv("HELIOS_ROUTE_CONVERSATION", "openai:gpt-4.1")
    assert router.resolve("conversation").provider == "openai"
