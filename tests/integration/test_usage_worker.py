"""The pipeline's promise: nothing lost, nothing counted twice."""

import asyncio
import os
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

import asyncpg
import pytest
from redis.asyncio import Redis

from konekogate.db.repositories import usage
from konekogate.db.repositories.usage import UsageEvent
from konekogate.services import usage_stream
from konekogate.workers.usage_worker import consume

pytestmark = pytest.mark.anyio

ORG_SQL = "insert into orgs (name) values ('o') returning id"


async def make_key(conn: asyncpg.Connection) -> tuple[uuid.UUID, uuid.UUID]:
    org = await conn.fetchval(ORG_SQL)
    project = await conn.fetchval(
        "insert into projects (org_id, name) values ($1, $2) returning id", org, uuid.uuid4().hex
    )
    key = await conn.fetchval(
        "insert into api_keys (project_id, name, prefix, key_hash) "
        "values ($1, 'k', 'kg_live_test', $2) returning id",
        project,
        uuid.uuid4().bytes,
    )
    return org, key


def event(org: uuid.UUID, key: uuid.UUID) -> UsageEvent:
    return UsageEvent(
        uuid.uuid4(), key, org, "mock-echo", 10, 5, 200, None, 3, 7, datetime.now(UTC)
    )


async def run_until(
    redis: Redis, stream: str, consumer: str, done: Callable[[], Awaitable[bool]], **kw: int
) -> None:
    """Runs one consumer on a private stream until `done()` is true (or 5 s pass)."""
    db_url = os.environ["DATABASE_URL"].replace("+asyncpg", "")
    pool = await asyncpg.create_pool(db_url, min_size=1, max_size=2)

    async def sink(events: list[UsageEvent]) -> None:
        async with pool.acquire() as conn:
            await usage.insert_batch(conn, events)

    stop = asyncio.Event()
    task = asyncio.create_task(consume(redis, "pg", consumer, sink, stop, stream=stream, **kw))
    try:
        async with asyncio.timeout(5):
            while not await done():  # noqa: ASYNC110  (polling Postgres and Redis)
                await asyncio.sleep(0.05)
    finally:
        stop.set()
        await task
        await pool.close()


async def test_duplicate_delivery_is_counted_once(db_url: str) -> None:
    redis = Redis.from_url(os.environ["REDIS_URL"])  # pyright: ignore[reportUnknownMemberType]
    conn = await asyncpg.connect(db_url)
    stream = f"kg:usage:test:{uuid.uuid4()}"
    try:
        org, key = await make_key(conn)
        e = event(org, key)
        await redis.xgroup_create(stream, "pg", id="0", mkstream=True)
        for _ in range(2):  # at-least-once delivery means this can really happen
            await redis.xadd(stream, {"e": usage_stream._event.dump_json(e)})  # pyright: ignore[reportPrivateUsage]

        async def done() -> bool:
            return (await redis.xpending(stream, "pg"))["pending"] == 0 and bool(
                await conn.fetchval("select count(*) from usage_events where org_id = $1", org)
            )

        await run_until(redis, stream, "w1", done)
        assert await conn.fetchval("select count(*) from usage_events where org_id = $1", org) == 1
        daily = await conn.fetchrow(
            "select requests, prompt_tokens from usage_daily where org_id = $1", org
        )
        assert daily is not None
        assert (daily["requests"], daily["prompt_tokens"]) == (1, 10)
    finally:
        await redis.delete(stream)
        await redis.aclose()
        await conn.close()


async def test_crashed_consumers_entries_are_claimed_and_saved(db_url: str) -> None:
    redis = Redis.from_url(os.environ["REDIS_URL"])  # pyright: ignore[reportUnknownMemberType]
    conn = await asyncpg.connect(db_url)
    stream = f"kg:usage:test:{uuid.uuid4()}"
    try:
        org, key = await make_key(conn)
        await redis.xgroup_create(stream, "pg", id="0", mkstream=True)
        for _ in range(2):
            await redis.xadd(stream, {"e": usage_stream._event.dump_json(event(org, key))})  # pyright: ignore[reportPrivateUsage]
        # A consumer reads both entries and dies before saving or acking them.
        await redis.xreadgroup("pg", "crashed", {stream: ">"}, count=10)

        async def done() -> bool:
            n = await conn.fetchval("select count(*) from usage_events where org_id = $1", org)
            return n == 2 and (await redis.xpending(stream, "pg"))["pending"] == 0

        await run_until(redis, stream, "rescuer", done, claim_idle_ms=200)
        assert (await redis.xpending(stream, "pg"))["pending"] == 0
    finally:
        await redis.delete(stream)
        await redis.aclose()
        await conn.close()
