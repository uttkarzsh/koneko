from collections.abc import AsyncGenerator

import orjson
import pytest

from konekogate.api.sse import encode
from konekogate.providers.base import (
    Chunk,
    Delta,
    Done,
    Msg,
    NormalizedChatRequest,
    ProviderError,
    UsageChunk,
)
from konekogate.providers.mock import MockProvider
from konekogate.providers.router import Router
from konekogate.providers.stream import open_stream

pytestmark = pytest.mark.anyio


def request(model: str, text: str = "a b c") -> NormalizedChatRequest:
    return NormalizedChatRequest("r", model, (Msg("user", text),), 8192, 10, 1.0, 1.0, (), None)


async def chunks(*items: Chunk | Exception) -> AsyncGenerator[Chunk]:
    for item in items:
        if isinstance(item, Exception):
            raise item
        yield item


async def events(source: AsyncGenerator[Chunk], usage: bool = False) -> list[bytes]:
    out = encode(source, id="c1", created=1, model="m", include_usage=usage)
    return [e async for e in out]


async def test_sse_happy_path_with_usage() -> None:
    out = await events(chunks(Delta("hi"), UsageChunk(3, 1), Done("stop")), usage=True)
    parsed = [orjson.loads(e.removeprefix(b"data: ")) for e in out[:-1]]
    assert parsed[0]["choices"][0]["delta"] == {"role": "assistant", "content": ""}
    assert parsed[1]["choices"][0]["delta"] == {"content": "hi"}
    assert parsed[2]["choices"][0]["finish_reason"] == "stop"
    assert parsed[3]["usage"] == {"prompt_tokens": 3, "completion_tokens": 1, "total_tokens": 4}
    assert out[-1] == b"data: [DONE]\n\n"


async def test_sse_error_mid_stream_has_no_done() -> None:
    out = await events(chunks(Delta("hi"), ProviderError("boom")))
    assert b'"error"' in out[-1]
    assert b"[DONE]" not in b"".join(out)


async def test_first_token_timeout() -> None:
    with pytest.raises(ProviderError) as e:
        await open_stream(MockProvider(), request("mock-hang"), first_s=0.05, idle_s=1)
    assert e.value.status == 504


class _Settings:
    ollama_url = "http://127.0.0.1:9"
    first_token_timeout_s = 1.0
    idle_timeout_s = 1.0


async def test_router_fails_over_before_first_chunk() -> None:
    import httpx

    async with httpx.AsyncClient() as http:
        router = Router(http, _Settings())  # type: ignore[arg-type]
        req, stream = await router.open(
            [("mock", request("mock-500")), ("mock", request("mock-echo"))]
        )
        assert req.model_id == "mock-echo"
        assert await anext(stream) == Delta("a")
