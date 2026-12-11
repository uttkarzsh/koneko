"""Opens a provider stream safely: timeouts, and the first chunk before anything is sent."""

import asyncio
from collections.abc import AsyncGenerator

from konekogate.providers.base import Chunk, NormalizedChatRequest, Provider, ProviderError


async def _next(source: AsyncGenerator[Chunk], seconds: float) -> Chunk | None:
    try:
        async with asyncio.timeout(seconds):
            return await anext(source, None)  # None: the stream ended
    except TimeoutError as e:
        raise ProviderError(f"the model sent nothing for {seconds:g} s", status=504) from e


async def open_stream(
    provider: Provider, req: NormalizedChatRequest, first_s: float, idle_s: float
) -> AsyncGenerator[Chunk]:
    """Waits for the first chunk, so a failure here can still become a real HTTP error."""
    source = provider.stream(req)
    first = await _next(source, first_s)
    if first is None:
        raise ProviderError("the model returned an empty response")
    return _replay(first, source, idle_s)


async def _replay(
    first: Chunk, source: AsyncGenerator[Chunk], idle_s: float
) -> AsyncGenerator[Chunk]:
    try:
        yield first
        while (chunk := await _next(source, idle_s)) is not None:
            yield chunk
    finally:
        await source.aclose()  # stop the model when the caller stops reading
