"""AI provider layer: catalog, adapters, and the privacy-enforcing router."""

from helios.providers.base import (
    Adapter,
    ChatChunk,
    ChatRequest,
    Message,
    ModelInfo,
    ProviderError,
    ToolCall,
    build,
)
from helios.providers.catalog import CATALOG, ProviderSpec
from helios.providers.router import Connection, ModelRouter, Route, RouterError
from helios.providers.router import router as model_router

# Exported as `model_router`, not `router`: re-exporting the singleton under the same
# name as the `helios.providers.router` module makes `helios.providers.router` resolve
# to the instance, so anyone reaching for the module gets an object instead.

__all__ = [
    "CATALOG",
    "Adapter",
    "ChatChunk",
    "ChatRequest",
    "Connection",
    "Message",
    "ModelInfo",
    "ModelRouter",
    "ProviderError",
    "ProviderSpec",
    "Route",
    "RouterError",
    "ToolCall",
    "build",
    "model_router",
]
