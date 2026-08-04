"""The privacy tier is the product's strongest claim, so it gets the strictest tests.

"Marked private never reaches a cloud provider" has to hold with no flag, override or
fallback that defeats it — including when the user has explicitly pinned a cloud
provider for that task.
"""

from __future__ import annotations

import pytest

from helios.config import ProviderConfig, RoutingConfig, Settings
from helios.providers import catalog
from helios.providers.router import ModelRouter, RouterError


@pytest.fixture
def settings(monkeypatch):
    """Connect one local and one cloud provider, with keys faked as present."""
    monkeypatch.setattr("helios.providers.router.has_secret", lambda _: True)

    s = Settings()
    s.providers = {
        "ollama": ProviderConfig(enabled=True, default_model="llama3.2"),
        "openai": ProviderConfig(enabled=True, default_model="gpt-4.1"),
    }
    s.routing = RoutingConfig(prefer_local=True)
    return s


def test_private_never_routes_to_cloud(settings):
    router = ModelRouter(settings)
    route = router.resolve("conversation", private=True)

    assert route.tier == 0
    assert catalog.CATALOG[route.provider].tier == 0


def test_private_ignores_a_cloud_pin(settings):
    """A user pinning OpenAI must not silently widen the boundary for private work."""
    settings.routing.conversation = "openai:gpt-4.1"
    router = ModelRouter(settings)

    assert router.resolve("conversation").provider == "openai"
    assert router.resolve("conversation", private=True).provider == "ollama"


def test_private_fails_closed_when_no_local_provider(monkeypatch):
    """With only cloud connected, private work must error rather than leak."""
    monkeypatch.setattr("helios.providers.router.has_secret", lambda _: True)

    s = Settings()
    s.providers = {"openai": ProviderConfig(enabled=True, default_model="gpt-4.1")}
    router = ModelRouter(s)

    assert router.resolve("conversation").provider == "openai"
    with pytest.raises(RouterError, match="on-device"):
        router.resolve("conversation", private=True)


def test_tier_ceiling_zero_blocks_all_cloud(settings):
    """The on-device-only switch applies to ordinary work too, not just private."""
    settings.routing.max_privacy_tier = 0
    settings.routing.conversation = "openai:gpt-4.1"
    router = ModelRouter(settings)

    assert router.resolve("conversation").provider == "ollama"


def test_disabled_provider_is_never_selected(settings):
    settings.providers["ollama"].enabled = False
    router = ModelRouter(settings)

    assert router.resolve("conversation").provider == "openai"
    with pytest.raises(RouterError):
        router.resolve("conversation", private=True)


def test_provider_without_a_key_is_not_usable(monkeypatch, settings):
    monkeypatch.setattr("helios.providers.router.has_secret", lambda pid: pid != "openai")
    router = ModelRouter(settings)

    usable = {c.id for c in router.usable()}
    assert "openai" not in usable
    assert "ollama" in usable  # local providers need no key


def test_task_requires_a_capability_the_provider_advertises(settings):
    """Embedding must not resolve to a provider that cannot embed."""
    settings.providers = {
        "perplexity": ProviderConfig(enabled=True, default_model="sonar-pro")
    }
    router = ModelRouter(settings)

    assert router.resolve("conversation").provider == "perplexity"
    with pytest.raises(RouterError):
        router.resolve("embedding")


def test_a_pin_cannot_route_a_task_the_provider_cannot_do(settings):
    """A pin is a preference, not an override of what a provider is capable of.

    Found in the wild: `embedding` was pinned to a chat-only provider, so every embed
    call failed and semantic memory search silently turned itself off. The pin path
    checked tier and usability but never the capability the task needs.
    """
    settings.providers = {
        "perplexity": ProviderConfig(enabled=True, default_model="sonar-pro"),
        "openai": ProviderConfig(enabled=True, default_model="gpt-4.1"),
    }
    settings.routing.embedding = "perplexity:sonar-pro"
    router = ModelRouter(settings)

    route = router.resolve("embedding")
    assert route.provider == "openai", "fell back to a provider that can actually embed"
    assert route.reason != "pinned in settings"

    # The pin is still honoured for work that provider *can* do.
    settings.routing.conversation = "perplexity:sonar-pro"
    assert ModelRouter(settings).resolve("conversation").provider == "perplexity"


def test_an_impossible_pin_still_fails_closed(settings):
    """If nothing else can do the job, error — do not fall back to the broken pin."""
    settings.providers = {
        "perplexity": ProviderConfig(enabled=True, default_model="sonar-pro")
    }
    settings.routing.embedding = "perplexity:sonar-pro"
    router = ModelRouter(settings)

    with pytest.raises(RouterError):
        router.resolve("embedding")


def test_catalog_entries_are_internally_consistent():
    for spec in catalog.CATALOG.values():
        assert spec.tier in (0, 1, 2), f"{spec.id} has an unknown privacy tier"
        assert spec.capabilities, f"{spec.id} advertises no capabilities"
        assert spec.adapter in {"openai", "anthropic", "gemini", "cohere", "bedrock"}
        assert spec.base_url.startswith(("http://", "https://")), spec.id
        # Anything on loopback is on-device; anything else is not. Getting this
        # backwards would misroute private work.
        loopback = "127.0.0.1" in spec.base_url or "localhost" in spec.base_url
        if spec.tier == 0:
            assert loopback, f"{spec.id} is tier 0 but points off-machine"
