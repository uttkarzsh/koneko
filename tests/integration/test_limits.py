import os
import random
import uuid
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
from redis.asyncio import Redis

from konekogate.db.repositories.keys import KeyContext
from konekogate.limits.redis_limiter import Limiter
from konekogate.limits.reference_bucket import TokenBucket
from tests.conftest import sql, wait_for
from tests.integration.helpers import Setup, chat, setup


def set_limits(c: httpx.Client, s: Setup, **limits: int) -> None:
    assert c.patch(f"/admin/keys/{s.key_id}", json=limits, headers=s.admin).status_code == 200


@pytest.mark.anyio
@pytest.mark.parametrize("seed", range(20))
async def test_lua_matches_the_reference_bucket(db_url: str, seed: int) -> None:
    """Same random traffic through Lua and Python: every decision must be identical."""
    rng = random.Random(seed)
    cap = rng.choice([100, 1000, 40_000])
    key = KeyContext(uuid.uuid4(), uuid.uuid4(), 10**9, cap, 4)  # huge RPM: only TPM decides
    redis = Redis.from_url(os.environ["REDIS_URL"])  # pyright: ignore[reportUnknownMemberType]
    limiter = Limiter(redis)
    now = 1_000_000
    ref = TokenBucket.full(cap, now)
    try:
        for _ in range(300):
            now += rng.randint(0, 3_000)
            if rng.random() < 0.2:  # an answer used more or fewer tokens than reserved
                extra = rng.randint(-cap // 2, cap // 2)
                await limiter.settle(key, extra, now_ms=now)
                ref.settle(now, extra)
                continue
            cost = rng.randint(1, cap)
            d = await limiter.admit(key, cost, now_ms=now)
            wait = ref.take(now, cost)
            assert (d.allowed, d.retry_after_ms) == (wait == 0, wait)
    finally:
        await redis.aclose()


def test_rpm_limit_returns_429_with_retry_after(client: httpx.Client, db_url: str) -> None:
    s = setup(client)
    set_limits(client, s, rpm_limit=3)
    ok = [chat(client, s, "mock-echo") for _ in range(3)]
    assert [r.status_code for r in ok] == [200, 200, 200]
    assert ok[-1].headers["x-ratelimit-remaining-requests"] == "0"
    r = chat(client, s, "mock-echo")
    assert r.status_code == 429
    assert r.json()["error"]["code"] == "rate_limit_exceeded"
    assert int(r.headers["retry-after"]) == 20  # 3 per minute: one every 20 s
    query = "select status, prompt_tokens from usage_events where status = 429"
    assert [tuple(row) for row in wait_for(lambda: sql(db_url, query))] == [(429, 0)]


def test_100_concurrent_requests_vs_rpm_60(client: httpx.Client) -> None:
    s = setup(client)
    set_limits(client, s, rpm_limit=60, tpm_limit=1_000_000)
    with ThreadPoolExecutor(25) as pool:
        codes = list(pool.map(lambda _: chat(client, s, "mock-echo").status_code, range(100)))
    # Exactly 60, plus at most 1 refilled while the test runs (60/min = 1 per second).
    assert 60 <= codes.count(200) <= 61
    assert codes.count(200) + codes.count(429) == 100


def test_request_bigger_than_tpm_is_400_not_429(client: httpx.Client) -> None:
    s = setup(client)
    set_limits(client, s, tpm_limit=500)
    r = chat(client, s, "mock-echo", max_tokens=1000)
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "tokens_limit_exceeded"


def test_unused_reservation_is_refunded(client: httpx.Client) -> None:
    s = setup(client)
    set_limits(client, s, tpm_limit=3_000)
    first = chat(client, s, "mock-echo", max_tokens=1000)  # reserves ~1040, uses 6
    second = chat(client, s, "mock-echo", max_tokens=1000)
    assert first.status_code == second.status_code == 200
    # Without the refund, two reservations would leave under 1000.
    assert int(second.headers["x-ratelimit-remaining-tokens"]) > 1_900
