from dataclasses import dataclass
from uuid import UUID

from konekogate.db import DbConn


@dataclass(slots=True, frozen=True)
class UsageEvent:
    request_id: str
    api_key_id: UUID
    org_id: UUID
    model_id: str
    prompt_tokens: int
    completion_tokens: int
    status: int
    error_code: str | None
    ttft_ms: int | None
    latency_ms: int


async def insert(conn: DbConn, e: UsageEvent) -> None:
    await conn.execute(
        """
        insert into usage_events (request_id, api_key_id, org_id, model_id, prompt_tokens,
                                  completion_tokens, status, error_code, ttft_ms, latency_ms,
                                  created_at)
        values ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, now())
        on conflict (request_id) do nothing
        """,
        e.request_id,
        e.api_key_id,
        e.org_id,
        e.model_id,
        e.prompt_tokens,
        e.completion_tokens,
        e.status,
        e.error_code,
        e.ttft_ms,
        e.latency_ms,
    )
