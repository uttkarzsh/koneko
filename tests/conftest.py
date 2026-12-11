"""One Postgres and one Redis per test session (testcontainers), one real uvicorn server
and the usage worker (Postgres only; the Elasticsearch tests bring their own container).

A real server, not an in-process client, so client disconnects behave like production.
"""

import asyncio
import os
import socket
import threading
import time
from collections.abc import Callable, Iterator
from typing import Any

import asyncpg
import httpx
import pytest
import uvicorn
from alembic import command
from alembic.config import Config
from testcontainers.community.postgres import PostgresContainer
from testcontainers.community.redis import RedisContainer


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(scope="session")
def db_url() -> Iterator[str]:
    with PostgresContainer("postgres:17") as pg, RedisContainer("redis:7") as rd:
        url = (
            f"postgresql://{pg.username}:{pg.password}@{pg.get_container_host_ip()}:"
            f"{pg.get_exposed_port(5432)}/{pg.dbname}"
        )
        os.environ["DATABASE_URL"] = url.replace("postgresql://", "postgresql+asyncpg://")
        os.environ["REDIS_URL"] = (
            f"redis://{rd.get_container_host_ip()}:{rd.get_exposed_port(6379)}/0"
        )
        os.environ["JWT_SECRET"] = "test-secret-test-secret-test-secret"
        os.environ["OLLAMA_URL"] = "http://127.0.0.1:9"  # nothing listens: Ollama is "down"
        os.environ["FIRST_TOKEN_TIMEOUT_S"] = "1"
        os.environ["ELASTICSEARCH_URL"] = ""
        command.upgrade(Config("alembic.ini"), "head")
        yield url


def sql(url: str, query: str, *args: Any) -> list[asyncpg.Record]:
    async def run() -> list[asyncpg.Record]:
        conn = await asyncpg.connect(url)
        try:
            return await conn.fetch(query, *args)
        finally:
            await conn.close()

    return asyncio.run(run())


def wait_for[T](check: Callable[[], T], timeout: float = 5) -> T:
    """Polls until `check()` is truthy: the worker writes usage a moment after the request."""
    deadline = time.monotonic() + timeout
    while not (result := check()) and time.monotonic() < deadline:
        time.sleep(0.1)
    return result


@pytest.fixture(scope="session")
def base_url(db_url: str) -> Iterator[str]:
    from konekogate.config import get_settings
    from konekogate.main import create_app
    from konekogate.workers.usage_worker import run

    get_settings.cache_clear()
    worker_loop = asyncio.new_event_loop()
    stop = asyncio.Event()
    worker = threading.Thread(
        target=worker_loop.run_until_complete, args=(run(get_settings(), stop),), daemon=True
    )
    worker.start()
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(
        uvicorn.Config(create_app(), port=port, log_level="warning", access_log=False)
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join(5)
    worker_loop.call_soon_threadsafe(stop.set)
    worker.join(5)


@pytest.fixture
def client(base_url: str, db_url: str) -> Iterator[httpx.Client]:
    sql(
        db_url,
        "truncate usage_daily, usage_events, api_keys, projects, memberships, users, orgs cascade",
    )
    with httpx.Client(base_url=base_url, timeout=10) as c:
        yield c
