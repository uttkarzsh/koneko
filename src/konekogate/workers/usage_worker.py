"""Usage worker. Reads the kg:usage stream in two consumer groups:
`pg` writes usage_events + usage_daily, `es` writes searchable logs.

At-least-once: an entry is acked only after its batch is saved. If the worker dies first,
the entry stays pending and is claimed again (XAUTOCLAIM); the sinks ignore duplicates.

Run: uv run konekogate-worker
"""

import asyncio
import signal
import socket
from collections.abc import Awaitable, Callable
from typing import Any, cast

import asyncpg
import structlog
from elasticsearch import AsyncElasticsearch
from redis.asyncio import Redis
from redis.exceptions import ResponseError

from konekogate.config import Settings, get_settings
from konekogate.db.repositories import usage
from konekogate.db.repositories.usage import UsageEvent
from konekogate.logs import configure_logging
from konekogate.services import logs, usage_stream

log = structlog.get_logger()

BATCH = 500
BLOCK_MS = 1_000  # so a batch is written within ~1 s even when traffic is low

Sink = Callable[[list[UsageEvent]], Awaitable[None]]
Entry = tuple[bytes, dict[bytes, bytes] | None]


async def consume(
    redis: Redis,
    group: str,
    consumer: str,
    sink: Sink,
    stop: asyncio.Event,
    *,
    stream: str = usage_stream.STREAM,
    claim_idle_ms: int = 30_000,
) -> None:
    try:  # id=0: a new group starts from the oldest entry still in the stream
        await redis.xgroup_create(stream, group, id="0", mkstream=True)
    except ResponseError as e:
        if "BUSYGROUP" not in str(e):  # BUSYGROUP: it already exists, which is fine
            raise

    while not stop.is_set():
        # 1. Entries read but never acked for a while: their consumer crashed. Take them over.
        claim: list[Any] = await redis.xautoclaim(
            stream, group, consumer, claim_idle_ms, count=BATCH
        )
        claimed: list[Entry] = claim[1]
        entries: list[Entry] = claimed
        # 2. Otherwise, new entries (">" means never delivered to this group).
        if not entries:
            reply = cast(
                list[Any],
                await redis.xreadgroup(group, consumer, {stream: ">"}, count=BATCH, block=BLOCK_MS),
            )
            entries = reply[0][1] if reply else []
        if not entries:
            continue

        ids = [entry_id for entry_id, _ in entries]
        events: list[UsageEvent] = []
        for entry_id, fields in entries:
            try:
                events.append(usage_stream.decode(fields or {}))
            except (KeyError, ValueError):  # a broken entry would block the group forever
                log.error("usage_entry_skipped", group=group, entry_id=entry_id)
        try:
            if events:
                await sink(events)
        except Exception as e:  # not acked: retried after claim_idle_ms
            log.error("usage_batch_failed", group=group, size=len(events), error=repr(e))
            await asyncio.sleep(1)
            continue
        await redis.xack(stream, group, *ids)  # only after the batch is safely saved
        log.info("usage_batch_saved", group=group, size=len(events))


async def run(settings: Settings, stop: asyncio.Event) -> None:
    pool = await asyncpg.create_pool(settings.database_url, min_size=1, max_size=2)
    redis = Redis.from_url(settings.redis_url)  # pyright: ignore[reportUnknownMemberType]
    es = AsyncElasticsearch(settings.elasticsearch_url) if settings.elasticsearch_url else None
    consumer = socket.gethostname()

    async def to_postgres(events: list[UsageEvent]) -> None:
        async with pool.acquire() as conn:
            await usage.insert_batch(conn, events)

    try:
        tasks = [consume(redis, "pg", consumer, to_postgres, stop)]
        if es is not None:
            await logs.ensure_template(es)
            tasks.append(consume(redis, "es", consumer, lambda ev: logs.index_events(es, ev), stop))
        await asyncio.gather(*tasks)
    finally:
        if es is not None:
            await es.close()
        await redis.aclose()
        await pool.close()


def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_json)

    async def start() -> None:
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):  # finish the current batch, then exit
            loop.add_signal_handler(sig, stop.set)
        await run(settings, stop)

    asyncio.run(start())
