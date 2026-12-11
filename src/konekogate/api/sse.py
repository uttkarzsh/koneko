"""OpenAI's streaming format: one `data: {json}` event per chunk, then `data: [DONE]`."""

from collections.abc import AsyncGenerator
from typing import Any

import orjson
import structlog

from konekogate.errors import upstream_error
from konekogate.providers.base import Chunk, Delta, Done, ProviderError, UsageChunk

log = structlog.get_logger()


def event(payload: dict[str, Any]) -> bytes:
    return b"data: " + orjson.dumps(payload) + b"\n\n"  # the blank line ends the event


async def encode(
    chunks: AsyncGenerator[Chunk], *, id: str, created: int, model: str, include_usage: bool
) -> AsyncGenerator[bytes]:
    base: dict[str, Any] = {
        "id": id,
        "object": "chat.completion.chunk",
        "created": created,
        "model": model,
    }
    if include_usage:
        base["usage"] = None  # OpenAI sends null on every chunk except the usage one

    def choice(delta: dict[str, str], finish_reason: str | None = None) -> bytes:
        one = {"index": 0, "delta": delta, "finish_reason": finish_reason}
        return event({**base, "choices": [one]})

    usage: UsageChunk | None = None
    try:
        yield choice({"role": "assistant", "content": ""})
        async for chunk in chunks:
            match chunk:
                case Delta(content=text):
                    yield choice({"content": text})
                case UsageChunk():
                    usage = chunk  # providers send it before Done, OpenAI sends it after
                case Done(finish_reason=reason):
                    yield choice({}, reason)
        if include_usage and usage is not None:
            p, c = usage.prompt_tokens, usage.completion_tokens
            totals = {"prompt_tokens": p, "completion_tokens": c, "total_tokens": p + c}
            yield event({**base, "choices": [], "usage": totals})
        yield b"data: [DONE]\n\n"
    except ProviderError as e:
        # The 200 is already sent, so the error has to travel inside the stream. No [DONE].
        log.warning("stream_failed", error=str(e))
        yield event(upstream_error(e).body())
    finally:
        await chunks.aclose()
