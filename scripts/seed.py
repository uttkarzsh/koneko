"""Fill the dev database with realistic fake data.

Deterministic (fixed seeds) and rerunnable (truncates first).
Usage: uv run scripts/seed.py
"""

import asyncio
import hashlib
import os
import random
import time
import uuid
from datetime import UTC, datetime, timedelta

import asyncpg
from argon2 import PasswordHasher
from faker import Faker

# asyncpg wants plain postgresql://, Alembic wants postgresql+asyncpg://; accept either.
DATABASE_URL = os.environ.get(
    "DATABASE_URL", "postgresql://kg:kg@localhost:5432/konekogate"
).replace("postgresql+asyncpg://", "postgresql://")

N_ORGS, N_USERS, N_PROJECTS, N_KEYS, N_EVENTS = 20, 60, 40, 150, 200_000
N_UNUSED_KEYS = 15  # for the never-used-keys report
LOW_QUOTA_ORGS = 4  # for the above-80%-of-quota report
DAYS = 60

# model_id: (traffic weight, ttft range in ms, ms per output token)
MODELS: dict[str, tuple[int, tuple[int, int], float]] = {
    "qwen2.5:1.5b": (60, (150, 600), 12.0),
    "tinyllama:latest": (30, (60, 250), 6.0),
    "mock-echo": (10, (1, 5), 0.1),
}
# busiest 14:00 to 18:00 UTC
HOUR_WEIGHTS = [1, 1, 1, 1, 1, 1, 2, 3, 4, 5, 6, 6, 7, 8, 10, 10, 10, 10, 8, 6, 4, 3, 2, 1]

Row = tuple[object, ...]

rng = random.Random(42)
Faker.seed(42)
fake = Faker()
now = datetime.now(UTC)


def new_id() -> uuid.UUID:
    # from the seeded rng, so ids are identical on every run (uuid4() would not be)
    return uuid.UUID(int=rng.getrandbits(128), version=4)


def days_ago(lo: int, hi: int) -> datetime:
    return now - timedelta(days=rng.randint(lo, hi))


def build_orgs() -> list[Row]:
    rows: list[Row] = []
    for i in range(N_ORGS):
        quota = 50_000 if i < LOW_QUOTA_ORGS else rng.choice([5_000_000, 10_000_000, 20_000_000])
        rows.append((new_id(), fake.unique.company(), quota, days_ago(90, 365)))
    return rows


def build_users() -> list[Row]:
    pw_hash = PasswordHasher().hash("seed-password")  # once: argon2 is slow on purpose
    return [(new_id(), fake.unique.email(), pw_hash, days_ago(90, 365)) for _ in range(N_USERS)]


def build_memberships(orgs: list[Row], users: list[Row]) -> list[Row]:
    roles: dict[tuple[object, object], str] = {}
    for org, user in zip(orgs, users[:N_ORGS], strict=True):  # first 20 users own one org each
        roles[(org[0], user[0])] = "owner"
    for user in users[N_ORGS:]:
        for org in rng.sample(orgs, rng.randint(1, 3)):
            roles.setdefault((org[0], user[0]), rng.choices(["admin", "member"], [1, 3])[0])
    return [(o, u, role, days_ago(60, 90)) for (o, u), role in roles.items()]


def build_projects(orgs: list[Row]) -> list[Row]:
    owners = orgs + rng.choices(orgs, k=N_PROJECTS - N_ORGS)  # every org gets at least one
    return [
        (new_id(), org[0], f"{fake.word()}-{i}", days_ago(61, 90)) for i, org in enumerate(owners)
    ]


def build_keys(projects: list[Row]) -> list[Row]:
    owners = projects + rng.choices(projects, k=N_KEYS - N_PROJECTS)  # every project gets one
    rows: list[Row] = []
    for i, project in enumerate(owners):
        key = "kg_live_" + rng.randbytes(24).hex()
        rows.append(
            (
                new_id(),
                project[0],
                f"key-{i}",
                key[:16],
                hashlib.sha256(key.encode()).digest(),
                rng.choice([60, 120, 600]),
                rng.choice([40_000, 100_000, 400_000]),
                rng.choice([2, 4, 8]),
                days_ago(61, 90),  # created before any usage
            )
        )
    return rows


def event_time(hour: int) -> datetime:
    # 1 - sqrt(u) skews toward recent days, so traffic grows across the 60 days
    d = int(DAYS * (1 - rng.random() ** 0.5))
    t = (now - timedelta(days=d)).replace(
        hour=hour,
        minute=rng.randrange(60),
        second=rng.randrange(60),
        microsecond=rng.randrange(1_000_000),
    )
    return t - timedelta(days=1) if t > now else t


def build_events(keys: list[Row], key_org: dict[object, object]) -> list[Row]:
    used = keys[N_UNUSED_KEYS:]  # the first 15 keys never get traffic
    key_ids = rng.choices(
        [k[0] for k in used], weights=[1 / (r + 1) for r in range(len(used))], k=N_EVENTS
    )  # 1/rank weights: a few heavy keys and a long tail
    models = rng.choices(list(MODELS), weights=[m[0] for m in MODELS.values()], k=N_EVENTS)
    hours = rng.choices(range(24), weights=HOUR_WEIGHTS, k=N_EVENTS)

    rows: list[Row] = []
    for key_id, model, hour in zip(key_ids, models, hours, strict=True):
        _, (ttft_lo, ttft_hi), ms_per_tok = MODELS[model]
        # prompt <= 1500 and completion <= 500 fits even tinyllama's 2048 context
        prompt = min(int(rng.lognormvariate(5.5, 0.8)) + 20, 1500)
        completion = min(int(rng.lognormvariate(5.0, 0.7)) + 1, 500)
        ttft: int | None = rng.randint(ttft_lo, ttft_hi)
        cached = False
        roll = rng.random()
        if roll < 0.04:  # rejected at admission: nothing reached the model
            status, code, prompt, completion, ttft = 429, "rate_limit_exceeded", 0, 0, None
            latency = rng.randint(1, 5)
        elif roll < 0.06:  # upstream failed before the first token
            status, code, completion, ttft = 500, "upstream_error", 0, None
            latency = rng.randint(100, 2000)
        elif roll < 0.07:  # client hung up mid-stream
            status, code = 499, "client_disconnected"
            completion = rng.randint(1, completion)
            latency = ttft + int(completion * ms_per_tok)
        else:
            status, code = 200, None
            cached = rng.random() < 0.05
            if cached:
                ttft = rng.randint(1, 5)
                latency = ttft + rng.randint(1, 15)
            else:
                latency = ttft + int(completion * ms_per_tok * rng.uniform(0.8, 1.3))
        rows.append(
            (
                new_id(),
                key_id,
                key_org[key_id],
                model,
                prompt,
                completion,
                status,
                code,
                cached,
                ttft,
                latency,
                event_time(hour),
            )
        )
    return rows


ROLLUP_SQL = """
insert into usage_daily (org_id, day, model_id, requests, prompt_tokens, completion_tokens)
select org_id, (created_at at time zone 'UTC')::date, model_id,
       count(*), sum(prompt_tokens), sum(completion_tokens)
from usage_events
group by 1, 2, 3
"""

LAST_USED_SQL = """
update api_keys k set last_used_at = u.last
from (select api_key_id, max(created_at) as last from usage_events group by 1) u
where k.id = u.api_key_id
"""

COUNTS_SQL = """
select (select count(*) from orgs) as orgs, (select count(*) from users) as users,
       (select count(*) from memberships) as memberships,
       (select count(*) from projects) as projects, (select count(*) from api_keys) as keys,
       (select count(*) from usage_events) as events,
       (select count(*) from usage_daily) as daily_rows
"""


async def main() -> None:
    started = time.perf_counter()
    orgs = build_orgs()
    users = build_users()
    memberships = build_memberships(orgs, users)
    projects = build_projects(orgs)
    keys = build_keys(projects)
    project_org = {p[0]: p[1] for p in projects}
    key_org = {k[0]: project_org[k[1]] for k in keys}
    events = build_events(keys, key_org)
    print(f"generated in {time.perf_counter() - started:.1f}s")

    conn = await asyncpg.connect(DATABASE_URL)
    try:
        async with conn.transaction():  # all or nothing: never a half-seeded database
            await conn.execute(
                "truncate usage_daily, usage_events, api_keys, projects, memberships, users, orgs"
            )
            await conn.copy_records_to_table(
                "orgs", records=orgs, columns=["id", "name", "monthly_token_quota", "created_at"]
            )
            await conn.copy_records_to_table(
                "users", records=users, columns=["id", "email", "password_hash", "created_at"]
            )
            await conn.copy_records_to_table(
                "memberships",
                records=memberships,
                columns=["org_id", "user_id", "role", "created_at"],
            )
            await conn.copy_records_to_table(
                "projects", records=projects, columns=["id", "org_id", "name", "created_at"]
            )
            await conn.copy_records_to_table(
                "api_keys",
                records=keys,
                columns=[
                    "id",
                    "project_id",
                    "name",
                    "prefix",
                    "key_hash",
                    "rpm_limit",
                    "tpm_limit",
                    "max_concurrency",
                    "created_at",
                ],
            )
            await conn.copy_records_to_table(
                "usage_events",
                records=events,
                columns=[
                    "request_id",
                    "api_key_id",
                    "org_id",
                    "model_id",
                    "prompt_tokens",
                    "completion_tokens",
                    "status",
                    "error_code",
                    "cached",
                    "ttft_ms",
                    "latency_ms",
                    "created_at",
                ],
            )
            await conn.execute(ROLLUP_SQL)
            await conn.execute(LAST_USED_SQL)
        await conn.execute("analyze")  # fresh planner stats, or tonight's EXPLAIN is wrong
        counts = await conn.fetchrow(COUNTS_SQL)
    finally:
        await conn.close()
    print(dict(counts or {}), f"total {time.perf_counter() - started:.1f}s")


if __name__ == "__main__":
    asyncio.run(main())
