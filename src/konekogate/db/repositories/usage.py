from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from konekogate.db import DbConn


@dataclass(slots=True, frozen=True)
class UsageEvent:
    request_id: UUID
    api_key_id: UUID
    org_id: UUID
    model_id: str
    prompt_tokens: int
    completion_tokens: int
    status: int
    error_code: str | None
    ttft_ms: int | None
    latency_ms: int
    created_at: datetime


# One round trip per batch. `on conflict do nothing` + `returning` means only rows that are
# new reach the rollup, so a redelivered event is never counted twice.
_INSERT_BATCH = """
with ins as (
  insert into usage_events (request_id, api_key_id, org_id, model_id, prompt_tokens,
                            completion_tokens, status, error_code, ttft_ms, latency_ms, created_at)
  select * from unnest($1::uuid[], $2::uuid[], $3::uuid[], $4::text[], $5::int[], $6::int[],
                       $7::smallint[], $8::text[], $9::int[], $10::int[], $11::timestamptz[])
  on conflict (request_id) do nothing
  returning org_id, (created_at at time zone 'UTC')::date as day, model_id,
            prompt_tokens, completion_tokens
)
insert into usage_daily (org_id, day, model_id, requests, prompt_tokens, completion_tokens)
select org_id, day, model_id, count(*), sum(prompt_tokens), sum(completion_tokens)
from ins group by org_id, day, model_id
on conflict (org_id, day, model_id) do update set
  requests = usage_daily.requests + excluded.requests,
  prompt_tokens = usage_daily.prompt_tokens + excluded.prompt_tokens,
  completion_tokens = usage_daily.completion_tokens + excluded.completion_tokens
"""

_TOUCH_KEYS = """
update api_keys k set last_used_at = greatest(k.last_used_at, u.last)
from (select unnest($1::uuid[]) as id, unnest($2::timestamptz[]) as last) u
where k.id = u.id
"""


async def insert_batch(conn: DbConn, events: list[UsageEvent]) -> None:
    async with conn.transaction():
        await conn.execute(
            _INSERT_BATCH,
            [e.request_id for e in events],
            [e.api_key_id for e in events],
            [e.org_id for e in events],
            [e.model_id for e in events],
            [e.prompt_tokens for e in events],
            [e.completion_tokens for e in events],
            [e.status for e in events],
            [e.error_code for e in events],
            [e.ttft_ms for e in events],
            [e.latency_ms for e in events],
            [e.created_at for e in events],
        )
        last: dict[UUID, datetime] = {}
        for e in events:
            last[e.api_key_id] = max(last.get(e.api_key_id, e.created_at), e.created_at)
        await conn.execute(_TOUCH_KEYS, list(last), list(last.values()))
