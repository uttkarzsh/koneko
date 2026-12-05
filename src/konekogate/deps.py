from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Annotated

# from uuid import UUID
import asyncpg
import httpx
from fastapi import Depends, Request

# from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from redis.asyncio import Redis

from konekogate.config import Settings, get_settings
from konekogate.db import DbConn

# from konekogate.errors import unauthorized
# from konekogate.services.auth import decode_access_token


@dataclass(slots=True, frozen=True)
class Resources:
    pool: "asyncpg.Pool[asyncpg.Record]"
    redis: Redis
    http: httpx.AsyncClient


def get_resources(request: Request) -> Resources:
    return request.app.state.resources


async def get_conn(
    res: Annotated[Resources, Depends(get_resources)],
) -> AsyncIterator[DbConn]:
    async with res.pool.acquire() as conn:  # one pooled connection per request
        yield conn


# _bearer = HTTPBearer(auto_error=False)  # we raise our own OpenAI-shaped 401


# async def current_user(
#     creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
#     settings: Annotated[Settings, Depends(get_settings)],
# ) -> UUID:
#     if creds is None:
#         raise unauthorized("missing bearer token")
#     return decode_access_token(creds.credentials, settings)


SettingsDep = Annotated[Settings, Depends(get_settings)]
ResourcesDep = Annotated[Resources, Depends(get_resources)]
Conn = Annotated[DbConn, Depends(get_conn)]
# CurrentUser = Annotated[UUID, Depends(current_user)]
