"""Request logs in Elasticsearch: one index per day (kg-logs-YYYY.MM.DD), searchable by org."""

import base64
from datetime import datetime
from typing import Any
from uuid import UUID

import orjson
from elasticsearch import AsyncElasticsearch
from elasticsearch.helpers import async_bulk

from konekogate.db import DbConn
from konekogate.db.repositories.usage import UsageEvent
from konekogate.errors import OpenAIError, bad_request
from konekogate.services.access import require_role

_KEYWORD = {"type": "keyword"}
_INT = {"type": "integer"}
TEMPLATE: dict[str, Any] = {
    "settings": {"number_of_shards": 1, "number_of_replicas": 0},  # one node: no replicas
    "mappings": {
        "dynamic": "strict",  # a typo in a field name fails loudly instead of adding a field
        "properties": {
            "@timestamp": {"type": "date"},
            "request_id": _KEYWORD,  # keyword: exact match and sort, no text analysis
            "org_id": _KEYWORD,
            "api_key_id": _KEYWORD,
            "model_id": _KEYWORD,
            "status": {"type": "short"},
            "error_code": _KEYWORD,
            "prompt_tokens": _INT,
            "completion_tokens": _INT,
            "ttft_ms": _INT,
            "latency_ms": _INT,
        },
    },
}


async def ensure_template(es: AsyncElasticsearch) -> None:
    """Every new kg-logs-* index gets these mappings. Safe to call on every start."""
    await es.indices.put_index_template(
        name="kg-logs", index_patterns=["kg-logs-*"], template=TEMPLATE
    )


def _doc(e: UsageEvent) -> dict[str, Any]:
    return {
        "@timestamp": e.created_at.isoformat(),
        "request_id": str(e.request_id),
        "org_id": str(e.org_id),
        "api_key_id": str(e.api_key_id),
        "model_id": e.model_id,
        "status": e.status,
        "error_code": e.error_code,
        "prompt_tokens": e.prompt_tokens,
        "completion_tokens": e.completion_tokens,
        "ttft_ms": e.ttft_ms,
        "latency_ms": e.latency_ms,
    }


async def index_events(es: AsyncElasticsearch, events: list[UsageEvent]) -> None:
    actions = [
        {
            "_index": f"kg-logs-{e.created_at:%Y.%m.%d}",
            "_id": str(e.request_id),  # the same event twice overwrites itself: no duplicates
            "_source": _doc(e),
        }
        for e in events
    ]
    await async_bulk(es, actions)


def _cursor(sort: list[Any]) -> str:
    return base64.urlsafe_b64encode(orjson.dumps(sort)).decode()


def _uncursor(cursor: str) -> list[Any]:
    try:
        return orjson.loads(base64.urlsafe_b64decode(cursor))
    except ValueError as e:
        raise bad_request("invalid cursor", param="after") from e


async def search(
    es: AsyncElasticsearch,
    org_id: UUID,
    *,
    status: int | None = None,
    model: str | None = None,
    key_id: UUID | None = None,
    error_code: str | None = None,
    since: datetime | None = None,
    size: int = 50,
    after: str | None = None,
) -> tuple[list[dict[str, Any]], str | None]:
    """Newest first. Returns (logs, cursor for the next page or None)."""
    filters: list[dict[str, Any]] = [{"term": {"org_id": str(org_id)}}]  # never other orgs
    for field, value in [
        ("status", status),
        ("model_id", model),
        ("api_key_id", str(key_id) if key_id else None),
        ("error_code", error_code),
    ]:
        if value is not None:
            filters.append({"term": {field: value}})
    if since is not None:
        filters.append({"range": {"@timestamp": {"gte": since.isoformat()}}})

    resp = await es.search(
        index="kg-logs-*",
        query={"bool": {"filter": filters}},  # filter context: no scoring, cacheable
        sort=[{"@timestamp": "desc"}, {"request_id": "desc"}],  # request_id breaks ties
        size=size,
        search_after=_uncursor(after) if after else None,
    )
    hits: list[dict[str, Any]] = resp["hits"]["hits"]
    cursor = _cursor(hits[-1]["sort"]) if len(hits) == size else None
    return [h["_source"] for h in hits], cursor


async def search_org_logs(
    conn: DbConn, es: AsyncElasticsearch | None, user_id: UUID, org_id: UUID, **filters: Any
) -> tuple[list[dict[str, Any]], str | None]:
    await require_role(conn, user_id, org_id, "member")
    if es is None:
        raise OpenAIError(503, "server_error", "logs_unavailable", "log search is not configured")
    return await search(es, org_id, **filters)
