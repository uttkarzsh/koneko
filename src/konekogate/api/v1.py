"""Data plane. Every route needs an API key."""

import time

from fastapi import APIRouter, Request, Response
from fastapi.responses import StreamingResponse

from konekogate import metrics
from konekogate.api import sse
from konekogate.db.repositories import models
from konekogate.deps import CurrentKey, ResourcesDep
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
from konekogate.errors import bad_request, rate_limited, upstream_error
from konekogate.limits import redis_limiter
from konekogate.providers.base import ProviderError, collect
from konekogate.services import chat
from konekogate.services.usage import Meter

router = APIRouter(prefix="/v1", tags=["v1"])


@router.get("/models")
async def list_models(_: CurrentKey, res: ResourcesDep) -> ModelList:
    async with res.pool.acquire(timeout=5) as conn:
        found = await models.list_enabled(conn)
    return ModelList(data=[ModelCard.model_validate(m, from_attributes=True) for m in found])


# response_model is explicit because FastAPI can't build one from "ChatCompletion or a stream".
@router.post("/chat/completions", response_model=ChatCompletion)
async def chat_completions(
    body: ChatRequest, request: Request, response: Response, key: CurrentKey, res: ResourcesDep
) -> ChatCompletion | StreamingResponse:
    request_id: str = request.state.request_id
    attempts = await chat.prepare(res.pool, body, request_id)

    # Reserve the worst case (whole prompt + every allowed output token), settle later.
    prompt = chat.estimate_tokens(body.messages)
    cost = prompt + attempts[0][1].max_tokens
    if cost > key.tpm_limit:  # would never fit, so waiting can't help: 400, not 429
        raise bad_request(
            f"this request needs about {cost} tokens, above this key's limit of "
            f"{key.tpm_limit} per minute; lower max_tokens",
            code="tokens_limit_exceeded",
        )
    # Nothing reserved yet: if this request is rejected, its usage event has 0 tokens.
    meter = Meter(res.pool, res.redis, request_id, key, attempts[0][1].model_id, res.limiter, 0, 0)
    decision = await res.limiter.admit(key, cost)
    limit_headers = redis_limiter.headers(key, decision)
    if not decision.allowed:
        await meter.save(429, "rate_limit_exceeded")  # logged, so 429s are searchable
        metrics.RATE_LIMITED.labels(decision.limit).inc()
        raise rate_limited(decision.limit, decision.retry_after_ms, limit_headers)
    response.headers.update(limit_headers)
    meter.reserved, meter.prompt_tokens = cost, prompt
    try:
        req, chunks = await res.router.open(attempts)
    except ProviderError as e:  # every attempt failed before its first chunk
        err = upstream_error(e)
        await meter.save(err.status, err.code)
        raise err from e
    meter.model_id = req.model_id  # may be the fallback
    chunks = meter.watch(chunks)

    chat_id, created = completion_id(request_id), int(time.time())
    if body.stream:
        include_usage = body.stream_options is not None and body.stream_options.include_usage
        events = sse.encode(
            chunks, id=chat_id, created=created, model=req.model_id, include_usage=include_usage
        )
        return StreamingResponse(
            events,
            media_type="text/event-stream",
            headers={"cache-control": "no-cache", "x-accel-buffering": "no", **limit_headers},
        )
    try:
        result = await collect(chunks)  # same stream, gathered into one answer
    except ProviderError as e:
        raise upstream_error(e) from e

    return ChatCompletion(
        id=chat_id,
        created=created,
        model=req.model_id,  # like OpenAI: the model that answered, not the alias you sent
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
