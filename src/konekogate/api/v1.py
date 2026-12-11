"""Data plane. Every route needs an API key."""

import time

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

from konekogate.api import sse
from konekogate.db.repositories import models
from konekogate.deps import CurrentKey, ResourcesDep, SettingsDep
from konekogate.domain.schemas import (
    AssistantMessage,
    ChatCompletion,
    ChatRequest,
    Choice,
    ModelCard,
    ModelList,
    Usage,
    completion_id,
)
from konekogate.errors import bad_request, upstream_error
from konekogate.providers.base import ProviderError, collect
from konekogate.providers.mock import MockProvider
from konekogate.providers.stream import open_stream
from konekogate.services import chat

router = APIRouter(prefix="/v1", tags=["v1"])
_mock = MockProvider()  # Day 3B: replaced by the router


@router.get("/models")
async def list_models(_: CurrentKey, res: ResourcesDep) -> ModelList:
    async with res.pool.acquire(timeout=5) as conn:
        found = await models.list_enabled(conn)
    return ModelList(data=[ModelCard.model_validate(m, from_attributes=True) for m in found])


# response_model is explicit because FastAPI can't build one from "ChatCompletion or a stream".
@router.post("/chat/completions", response_model=ChatCompletion)
async def chat_completions(
    body: ChatRequest, request: Request, _: CurrentKey, res: ResourcesDep, settings: SettingsDep
) -> ChatCompletion | StreamingResponse:
    request_id: str = request.state.request_id
    model, req = await chat.prepare(res.pool, body, request_id)
    if model.provider != "mock":
        raise bad_request(f"model '{model.id}' is not available yet", "model_not_available")

    chat_id, created = completion_id(request_id), int(time.time())
    try:
        chunks = await open_stream(
            _mock, req, settings.first_token_timeout_s, settings.idle_timeout_s
        )
        if body.stream:
            include_usage = body.stream_options is not None and body.stream_options.include_usage
            events = sse.encode(
                chunks, id=chat_id, created=created, model=model.id, include_usage=include_usage
            )
            return StreamingResponse(
                events,
                media_type="text/event-stream",
                headers={"cache-control": "no-cache", "x-accel-buffering": "no"},
            )
        result = await collect(chunks)  # same stream, gathered into one answer
    except ProviderError as e:
        raise upstream_error(e) from e

    return ChatCompletion(
        id=chat_id,
        created=created,
        model=model.id,  # like OpenAI: the resolved model, not the alias you sent
        choices=[
            Choice(
                index=0,
                message=AssistantMessage(content=result.text),
                finish_reason=result.finish_reason,
            )
        ],
        usage=Usage(
            prompt_tokens=result.prompt_tokens,
            completion_tokens=result.completion_tokens,
            total_tokens=result.prompt_tokens + result.completion_tokens,
        ),
    )
