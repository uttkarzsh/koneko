"""Turns a client's ChatRequest into what a provider needs, or a clear 400/404."""

from contextlib import suppress

from konekogate.db import DbPool
from konekogate.db.repositories import models
from konekogate.db.repositories.models import Model
from konekogate.domain.schemas import ChatMessage, ChatRequest
from konekogate.errors import OpenAIError, bad_request, not_found
from konekogate.providers.base import Msg, NormalizedChatRequest

_DEFAULT_OUTPUT = 1024
_TEMPLATE_TOKENS = 32  # qwen's chat template added ~28 tokens on Day 0


def estimate_tokens(messages: list[ChatMessage]) -> int:
    """A guess without a tokenizer. 3 bytes per token is a bit high for English on purpose:
    guessing low means Ollama silently cuts the prompt."""
    return _TEMPLATE_TOKENS + sum(4 + len(m.content.encode()) // 3 for m in messages)


def output_budget(body: ChatRequest, window: int) -> int:
    """How many tokens the model may write. Prompt and answer share the context window."""
    prompt = estimate_tokens(body.messages)
    wanted = body.output_limit
    if prompt + (wanted or 1) > window:
        raise bad_request(
            f"This model's context window is {window} tokens, but you asked for about "
            f"{prompt + (wanted or 0)} (~{prompt} in the messages, {wanted or 0} in the answer)",
            code="context_length_exceeded",
            param="messages",
        )
    return wanted or min(_DEFAULT_OUTPUT, window - prompt)


# Tried when the first model fails before its first chunk.
FALLBACKS = {"qwen2.5:1.5b": "tinyllama:latest", "mock-500": "mock-echo"}

Attempt = tuple[str, NormalizedChatRequest]  # (provider name, request)


async def prepare(pool: DbPool, body: ChatRequest, request_id: str) -> list[Attempt]:
    async with pool.acquire(timeout=5) as conn:  # given back before the model is called
        model = await models.resolve(conn, body.model)
        if model is None:
            raise not_found(f"The model '{body.model}' does not exist", code="model_not_found")
        backup = FALLBACKS.get(model.id)
        backup_model = await models.resolve(conn, backup) if backup else None

    attempts = [(model.provider, _normalize(body, model, request_id))]  # 400 if too long
    if backup_model is not None:
        # no backup if the prompt doesn't fit the backup's smaller window
        with suppress(OpenAIError):
            attempts.append((backup_model.provider, _normalize(body, backup_model, request_id)))
    return attempts


def _normalize(body: ChatRequest, model: Model, request_id: str) -> NormalizedChatRequest:
    return NormalizedChatRequest(
        request_id=request_id,
        model_id=model.id,
        num_ctx=model.context_window,
        messages=tuple(Msg(m.role, m.content) for m in body.messages),
        max_tokens=output_budget(body, model.context_window),
        temperature=body.temperature,
        top_p=body.top_p,
        stop=(body.stop,) if isinstance(body.stop, str) else tuple(body.stop or ()),
        seed=body.seed,
    )
