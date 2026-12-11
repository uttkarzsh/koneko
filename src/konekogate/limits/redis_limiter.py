"""RPM + TPM token buckets in Redis. One Lua script per decision, so it is atomic:
two requests can never both take the last token. Must match reference_bucket.py.
"""

import time
from dataclasses import dataclass
from typing import Any, cast

import structlog
from redis.asyncio import Redis
from redis.exceptions import RedisError

from konekogate.db.repositories.keys import KeyContext

log = structlog.get_logger()

# KEYS: rpm bucket, tpm bucket. ARGV: now_ms, rpm_cap, tpm_cap, cost.
# Returns {allowed, which limit, retry_after_ms or remaining requests, remaining tokens}.
# Lua would store numbers with 14 digits and lose precision; '%.17g' keeps them exact.
ADMIT = """
local function num(x) return string.format('%.17g', x) end
local now, cost = tonumber(ARGV[1]), tonumber(ARGV[4])
local function refill(key, cap)
  local b = redis.call('HMGET', key, 'tokens', 'ts')
  local tokens, ts = tonumber(b[1]) or cap, tonumber(b[2]) or now
  local rate = cap / 60000
  return math.min(cap, tokens + (now - ts) * rate), rate
end
local r, rr = refill(KEYS[1], tonumber(ARGV[2]))
local t, tr = refill(KEYS[2], tonumber(ARGV[3]))
if r < 1 then return {0, 'requests', math.ceil((1 - r) / rr), 0} end
if t < cost then return {0, 'tokens', math.ceil((cost - t) / tr), 0} end
redis.call('HSET', KEYS[1], 'tokens', num(r - 1), 'ts', now)
redis.call('HSET', KEYS[2], 'tokens', num(t - cost), 'ts', now)
redis.call('PEXPIRE', KEYS[1], 120000)
redis.call('PEXPIRE', KEYS[2], 120000)
return {1, 'ok', math.floor(r - 1), math.floor(t - cost)}
"""

# KEYS: tpm bucket. ARGV: now_ms, tpm_cap, extra (actual - reserved; negative = refund).
SETTLE = """
local function num(x) return string.format('%.17g', x) end
local now, cap, extra = tonumber(ARGV[1]), tonumber(ARGV[2]), tonumber(ARGV[3])
local b = redis.call('HMGET', KEYS[1], 'tokens', 'ts')
local tokens, ts = tonumber(b[1]) or cap, tonumber(b[2]) or now
local t = math.min(cap, tokens + (now - ts) * (cap / 60000))  -- same order as Python
redis.call('HSET', KEYS[1], 'tokens', num(math.min(cap, t - extra)), 'ts', now)
redis.call('PEXPIRE', KEYS[1], 120000)
return 1
"""


@dataclass(slots=True, frozen=True)
class Decision:
    allowed: bool
    limit: str  # 'ok', 'requests' or 'tokens'
    retry_after_ms: int
    remaining_requests: int
    remaining_tokens: int


def _keys(key: KeyContext) -> list[str]:
    # {id} is a hash tag: in Redis Cluster both buckets land on the same node.
    return [f"kg:rl:{{{key.key_id}}}:rpm", f"kg:rl:{{{key.key_id}}}:tpm"]


def _now_ms() -> int:
    return int(time.time() * 1000)


class Limiter:
    def __init__(self, redis: Redis) -> None:
        self._admit = redis.register_script(ADMIT)  # sent by hash (EVALSHA) after the first call
        self._settle = redis.register_script(SETTLE)

    async def admit(self, key: KeyContext, cost: int, now_ms: int | None = None) -> Decision:
        """Reserve 1 request and `cost` tokens, or say how long to wait."""
        args = [_now_ms() if now_ms is None else now_ms, key.rpm_limit, key.tpm_limit, cost]
        try:
            reply = cast(list[Any], await self._admit(keys=_keys(key), args=args))
        except RedisError as e:  # fail open: a Redis outage must not take the API down
            log.warning("rate_limit_skipped", error=str(e))
            return Decision(True, "ok", 0, key.rpm_limit, key.tpm_limit)
        ok, limit, a, b = reply
        limit = limit.decode() if isinstance(limit, bytes) else str(limit)
        if ok:
            return Decision(True, limit, 0, int(a), int(b))
        return Decision(False, limit, int(a), 0, 0)

    async def settle(self, key: KeyContext, extra: int, now_ms: int | None = None) -> None:
        """After the answer: charge the tokens used beyond the reservation, or refund."""
        if extra == 0:
            return
        try:
            await self._settle(
                keys=_keys(key)[1:],
                args=[_now_ms() if now_ms is None else now_ms, key.tpm_limit, extra],
            )
        except RedisError as e:
            log.warning("rate_limit_settle_skipped", error=str(e))


def headers(key: KeyContext, d: Decision) -> dict[str, str]:
    return {
        "x-ratelimit-limit-requests": str(key.rpm_limit),
        "x-ratelimit-remaining-requests": str(d.remaining_requests),
        "x-ratelimit-limit-tokens": str(key.tpm_limit),
        "x-ratelimit-remaining-tokens": str(d.remaining_tokens),
    }
