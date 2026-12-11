import asyncio
from collections.abc import AsyncGenerator
from typing import Literal

from konekogate.providers.base import (
    Chunk,
    Delta,
    Done,
    NormalizedChatRequest,
    ProviderError,
    UsageChunk,
)


def count_tokens(text: str) -> int:
    """Mock tokenizer: one token per word. Deterministic, so tests can assert exact numbers."""
    return len(text.split())


class MockProvider:
    name = "mock"

    async def stream(self, req: NormalizedChatRequest) -> AsyncGenerator[Chunk]:
        model = req.model_id
        if model == "mock-500":  # fails before the first chunk: failover is allowed (Day 3)
            raise ProviderError("mock upstream returned 500", status=500)
        if model == "mock-hang":  # never answers: only a timeout ends it (Day 3)
            await asyncio.Event().wait()

        last_user = next((m.content for m in reversed(req.messages) if m.role == "user"), "")
        words = last_user.split() or ["(empty)"]
        out = words[: req.max_tokens]
        finish: Literal["stop", "length"] = "length" if len(words) > req.max_tokens else "stop"

        for i, word in enumerate(out):
            if model == "mock-fail-after-5" and i == 5:  # dies mid-stream: no failover (Day 3)
                raise ProviderError("mock upstream died mid-stream", status=502)
            if model == "mock-slow":
                await asyncio.sleep(0.05)
            yield Delta(word if i == 0 else f" {word}")

        yield UsageChunk(sum(count_tokens(m.content) for m in req.messages), len(out))
        yield Done(finish)
