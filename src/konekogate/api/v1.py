import time

from fastapi import APIRouter, Request

from konekogate.deps import Conn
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
from konekogate.errors import OpenAIError, bad_request, not_found
from konekogate.providers.base import Msg, NormalizedChatRequest, ProviderError, collect
from konekogate.providers.mock import MockProvider

router = APIRouter(prefix="/v1", tags=["v1"])
_mock = MockProvider()

_RESOLVE_MODEL = """
select id, provider, context_window
from models
where enabled
  and id = coalesce((select model_id from model_aliases where alias = $1), $1)
"""

_LIST_MODELS = """
select id, extract(epoch from created_at)::bigint as created, provider as owned_by
from models where enabled
union all
select a.alias, extract(epoch from m.created_at)::bigint, 'konekogate'
from model_aliases a join models m on m.id = a.model_id
where m.enabled
order by 1
"""


@router.get("/models")
async def list_models(conn: Conn) -> ModelList:
    rows = await conn.fetch(_LIST_MODELS)
    return ModelList(
        data=[ModelCard(id=r["id"], created=r["created"], owned_by=r["owned_by"]) for r in rows]
    )


@router.post("/chat/completions")
async def chat_completions(body: ChatRequest, request: Request, conn: Conn) -> ChatCompletion:
    if body.stream:
        raise bad_request("stream=true is not supported yet", "unsupported_parameter", "stream")
    model = await conn.fetchrow(_RESOLVE_MODEL, body.model)
    if model is None:
        raise not_found(f"The model '{body.model}' does not exist", code="model_not_found")
    if model["provider"] != "mock":
        raise bad_request(f"model '{model['id']}' is not available yet", "model_not_available")

    request_id: str = request.state.request_id
    req = NormalizedChatRequest(
        request_id=request_id,
        model_id=model["id"],
        messages=tuple(Msg(m.role, m.content) for m in body.messages),
        max_tokens=body.output_limit or 1024,  # Day 3: clamp against context_window
        temperature=body.temperature,
        top_p=body.top_p,
        stop=(body.stop,) if isinstance(body.stop, str) else tuple(body.stop or ()),
        seed=body.seed,
    )
    try:
        result = await collect(_mock.stream(req))
    except ProviderError as e:
        raise OpenAIError(502, "server_error", "upstream_error", str(e)) from e

    return ChatCompletion(
        id=completion_id(request_id),
        created=int(time.time()),
        model=model["id"],  # like OpenAI: the resolved model, not the alias you sent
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
