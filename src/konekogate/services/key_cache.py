"""60 s Redis cache for key lookups. Redis down means slower, never broken."""

import structlog
from pydantic import TypeAdapter
from redis.asyncio import Redis
from redis.exceptions import RedisError

from konekogate.db.repositories.keys import KeyContext

log = structlog.get_logger()
_TTL_S = 60
_context = TypeAdapter(KeyContext)  # dataclass <-> JSON, UUIDs included


def _name(key_hash: bytes) -> str:
    return f"kg:key:{key_hash.hex()}"  # the hash, so Redis never holds a usable key


async def get(redis: Redis, key_hash: bytes) -> KeyContext | None:
    try:
        cached = await redis.get(_name(key_hash))
    except RedisError as e:
        log.warning("key_cache_get_failed", error=str(e))
        return None
    return _context.validate_json(cached) if cached is not None else None


async def put(redis: Redis, key_hash: bytes, ctx: KeyContext) -> None:
    try:
        await redis.set(_name(key_hash), _context.dump_json(ctx), ex=_TTL_S)
    except RedisError as e:
        log.warning("key_cache_put_failed", error=str(e))


async def forget(redis: Redis, key_hash: bytes) -> None:
    """Call after the change is saved in Postgres, so the next request reads the new row."""
    try:
        await redis.delete(_name(key_hash))
    except RedisError as e:  # the old entry still expires within 60 s
        log.warning("key_cache_forget_failed", error=str(e))
