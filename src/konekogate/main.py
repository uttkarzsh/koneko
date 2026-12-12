from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

import asyncpg
import httpx
from elasticsearch import AsyncElasticsearch
from fastapi import FastAPI, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from redis.asyncio import Redis

from konekogate.api import admin, auth, v1
from konekogate.config import get_settings
from konekogate.deps import Resources, ResourcesDep
from konekogate.errors import install_error_handlers
from konekogate.limits.redis_limiter import Limiter
from konekogate.logs import RequestIdMiddleware, configure_logging
from konekogate.providers.router import Router


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
    settings = get_settings()
    pool = await asyncpg.create_pool(settings.database_url, min_size=2, max_size=10)
    redis = Redis.from_url(settings.redis_url)  # pyright: ignore[reportUnknownMemberType]
    http = httpx.AsyncClient(timeout=httpx.Timeout(10.0, connect=2.0))
    router = Router(http, settings)
    es = AsyncElasticsearch(settings.elasticsearch_url) if settings.elasticsearch_url else None
    app.state.resources = Resources(
        pool=pool, redis=redis, http=http, router=router, limiter=Limiter(redis), es=es
    )
    try:
        yield
    finally:  # reverse order of creation
        if es is not None:
            await es.close()
        await http.aclose()
        await redis.aclose()
        await pool.close()


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.log_json)
    app = FastAPI(title="KonekoGate", version="0.1.0", lifespan=lifespan)
    app.add_middleware(RequestIdMiddleware)
    install_error_handlers(app)
    app.include_router(v1.router)
    app.include_router(auth.router)
    app.include_router(admin.router)

    @app.get("/healthz", tags=["ops"])
    async def healthz(res: ResourcesDep) -> dict[str, str]:
        await res.pool.fetchval("select 1")
        await res.redis.ping()  # pyright: ignore[reportUnknownMemberType]
        return {"status": "ok"}

    @app.get("/metrics", tags=["ops"], include_in_schema=False)
    async def metrics() -> Response:  # scraped by Prometheus
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    return app
