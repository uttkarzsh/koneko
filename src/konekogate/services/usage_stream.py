"""The usage queue: a Redis Stream. The API appends, the worker reads in consumer groups."""

from pydantic import TypeAdapter
from redis.asyncio import Redis

from konekogate.db.repositories.usage import UsageEvent

STREAM = "kg:usage"
_event = TypeAdapter(UsageEvent)


async def publish(redis: Redis, event: UsageEvent) -> None:
    # MAXLEN ~ caps memory if the worker is down for a long time (oldest entries go first).
    await redis.xadd(STREAM, {"e": _event.dump_json(event)}, maxlen=1_000_000, approximate=True)


def decode(fields: dict[bytes, bytes]) -> UsageEvent:
    return _event.validate_json(fields[b"e"])
