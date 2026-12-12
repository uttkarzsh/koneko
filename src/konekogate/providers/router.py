"""Tries each (provider, request) in order. Failover only before the first chunk."""

from collections.abc import AsyncGenerator, Sequence

import httpx
import structlog

from konekogate import metrics
from konekogate.config import Settings
from konekogate.providers.base import Chunk, NormalizedChatRequest, Provider, ProviderError
from konekogate.providers.mock import MockProvider
from konekogate.providers.ollama import OllamaProvider
from konekogate.providers.stream import open_stream

log = structlog.get_logger()


class Router:
    def __init__(self, http: httpx.AsyncClient, settings: Settings) -> None:
        self.providers: dict[str, Provider] = {
            "mock": MockProvider(),
            "ollama": OllamaProvider(http, settings.ollama_url),
        }
        self.first_s = settings.first_token_timeout_s
        self.idle_s = settings.idle_timeout_s

    async def open(
        self, attempts: Sequence[tuple[str, NormalizedChatRequest]]
    ) -> tuple[NormalizedChatRequest, AsyncGenerator[Chunk]]:
        """Returns the request that worked (its model_id is the model that answers)."""
        error = ProviderError("no provider to try")
        for provider, req in attempts:
            try:
                chunks = await open_stream(self.providers[provider], req, self.first_s, self.idle_s)
                return req, chunks
            except ProviderError as e:
                metrics.UPSTREAM_ERRORS.labels(provider).inc()
                log.warning("provider_failed", provider=provider, model=req.model_id, error=str(e))
                error = e
                if not e.retryable:
                    break
        raise error
