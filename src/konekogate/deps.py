from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

import httpx
from elasticsearch import AsyncElasticsearch
from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from redis.asyncio import Redis

from konekogate.config import Settings, get_settings
from konekogate.db import DbConn, DbPool
from konekogate.db.repositories.keys import KeyContext
from konekogate.errors import unauthorized
from konekogate.limits.redis_limiter import Limiter
from konekogate.providers.router import Router
from konekogate.services.auth import decode_access_token
from konekogate.services.keys import authenticate


@dataclass(slots=True, frozen=True)
class Resources:
    pool: DbPool
    redis: Redis
    http: httpx.AsyncClient
    router: Router
    limiter: Limiter
    es: AsyncElasticsearch | None


def get_resources(request: Request) -> Resources:
    return request.app.state.resources


async def get_conn(
    res: Annotated[Resources, Depends(get_resources)],
) -> AsyncIterator[DbConn]:
    async with res.pool.acquire(timeout=5) as conn:  # one pooled connection per request
        yield conn


_bearer = HTTPBearer(auto_error=False)  # we raise our own OpenAI-shaped 401


async def current_user(
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> UUID:
    if creds is None:
        raise unauthorized("missing bearer token")
    return decode_access_token(creds.credentials, settings)


async def current_key(
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    res: Annotated[Resources, Depends(get_resources)],
) -> KeyContext:
    if creds is None:
        raise unauthorized("missing API key", code="invalid_api_key")
    return await authenticate(res.pool, res.redis, creds.credentials)


SettingsDep = Annotated[Settings, Depends(get_settings)]
ResourcesDep = Annotated[Resources, Depends(get_resources)]
Conn = Annotated[DbConn, Depends(get_conn)]
CurrentUser = Annotated[UUID, Depends(current_user)]
CurrentKey = Annotated[KeyContext, Depends(current_key)]
