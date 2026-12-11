from collections.abc import AsyncGenerator, AsyncIterator
from dataclasses import dataclass
from typing import Literal, Protocol


@dataclass(slots=True, frozen=True)
class Msg:
    role: str
    content: str


@dataclass(slots=True, frozen=True)
class NormalizedChatRequest:
    """What providers see: aliases resolved, defaults applied, no OpenAI quirks."""

    request_id: str
    model_id: str
    messages: tuple[Msg, ...]
    num_ctx: int  # the model's context window, sent to Ollama
    max_tokens: int
    temperature: float
    top_p: float
    stop: tuple[str, ...]
    seed: int | None


@dataclass(slots=True)
class Delta:
    content: str


@dataclass(slots=True)
class UsageChunk:
    prompt_tokens: int
    completion_tokens: int


@dataclass(slots=True)
class Done:
    finish_reason: Literal["stop", "length"]


Chunk = Delta | UsageChunk | Done  # order: Delta*, UsageChunk, Done


class ProviderError(Exception):
    def __init__(self, message: str, *, status: int = 502, retryable: bool = True) -> None:
        super().__init__(message)
        self.status = status
        self.retryable = retryable


class Provider(Protocol):
    name: str

    # `def`, not `async def`: calling an async generator returns the iterator directly.
    def stream(self, req: NormalizedChatRequest) -> AsyncGenerator[Chunk]: ...


@dataclass(slots=True)
class Collected:
    text: str
    prompt_tokens: int
    completion_tokens: int
    finish_reason: Literal["stop", "length"]


async def collect(stream: AsyncIterator[Chunk]) -> Collected:
    parts: list[str] = []
    prompt = completion = 0
    finish: Literal["stop", "length"] = "stop"
    async for chunk in stream:
        match chunk:
            case Delta(content=text):
                parts.append(text)
            case UsageChunk(prompt_tokens=p, completion_tokens=c):
                prompt, completion = p, c
            case Done(finish_reason=reason):
                finish = reason
    return Collected("".join(parts), prompt, completion, finish)
