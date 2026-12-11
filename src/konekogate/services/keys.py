"""API key generation and the rules around creating, listing, changing and revoking keys."""

import hashlib
import secrets
import string
from uuid import UUID

from redis.asyncio import Redis

from konekogate.db import DbConn, DbPool
from konekogate.db.repositories import keys, projects
from konekogate.db.repositories.keys import ApiKey, KeyContext
from konekogate.errors import conflict, not_found, unauthorized
from konekogate.services import key_cache
from konekogate.services.access import Role, require_role

KEY_PREFIX = "kg_live_"
_BASE62 = string.digits + string.ascii_letters
_BODY_LEN = 43  # 62**43 > 2**256, so every 32-byte value fits in 43 base62 digits
_DISPLAY_LEN = len(KEY_PREFIX) + 8  # "kg_live_ab12cd34": enough to tell keys apart in a UI


def _base62(data: bytes) -> str:
    n = int.from_bytes(data)
    digits: list[str] = []
    while n:
        n, r = divmod(n, 62)
        digits.append(_BASE62[r])
    # Pad so every key has the same length, even when the random bytes start with zeros.
    return "".join(reversed(digits)).rjust(_BODY_LEN, "0")


def hash_key(plaintext: str) -> bytes:
    # sha256, not argon2: the key is 256 random bits (nothing to brute-force), and this
    # runs on every /v1 request, where a deliberately slow hash would cost ~50 ms.
    return hashlib.sha256(plaintext.encode()).digest()


def generate_key() -> tuple[str, str, bytes]:
    """(plaintext, display prefix, sha256). The plaintext is returned once, never stored."""
    plaintext = KEY_PREFIX + _base62(secrets.token_bytes(32))
    return plaintext, plaintext[:_DISPLAY_LEN], hash_key(plaintext)


async def _org_of_project(conn: DbConn, user_id: UUID, project_id: UUID, min_role: Role) -> None:
    org_id = await projects.org_id_of(conn, project_id)
    if org_id is None:
        raise not_found("project not found")
    await require_role(conn, user_id, org_id, min_role, missing="project not found")


async def _org_of_key(conn: DbConn, user_id: UUID, key_id: UUID) -> None:
    org_id = await keys.org_id_of(conn, key_id)
    if org_id is None:
        raise not_found("key not found")
    await require_role(conn, user_id, org_id, "admin", missing="key not found")


async def create_key(
    conn: DbConn, user_id: UUID, project_id: UUID, name: str, limits: tuple[int, int, int]
) -> tuple[ApiKey, str]:
    await _org_of_project(conn, user_id, project_id, "admin")
    plaintext, prefix, digest = generate_key()
    key = await keys.insert(conn, project_id, name, prefix, digest, limits)
    return key, plaintext


async def list_keys(conn: DbConn, user_id: UUID, project_id: UUID) -> list[ApiKey]:
    await _org_of_project(conn, user_id, project_id, "member")
    return await keys.list_for_project(conn, project_id)


async def update_key(
    conn: DbConn,
    redis: Redis,
    user_id: UUID,
    key_id: UUID,
    name: str | None,
    rpm: int | None,
    tpm: int | None,
    concurrency: int | None,
) -> ApiKey:
    await _org_of_key(conn, user_id, key_id)
    key = await keys.update(conn, key_id, name, rpm, tpm, concurrency)
    if key is None:  # it exists (checked above), so the update skipped it: revoked
        raise conflict("key is revoked", code="key_revoked")
    await _forget(conn, redis, key_id)  # new limits apply at once
    return key


async def revoke_key(conn: DbConn, redis: Redis, user_id: UUID, key_id: UUID) -> ApiKey:
    await _org_of_key(conn, user_id, key_id)
    key = await keys.revoke(conn, key_id)
    if key is None:
        raise not_found("key not found")
    await _forget(conn, redis, key_id)  # or the key keeps working for up to 60 s
    return key


async def _forget(conn: DbConn, redis: Redis, key_id: UUID) -> None:
    key_hash = await keys.hash_of(conn, key_id)
    if key_hash is not None:
        await key_cache.forget(redis, key_hash)


async def authenticate(pool: DbPool, redis: Redis, plaintext: str) -> KeyContext:
    """Data plane login: Redis first, then Postgres. Runs on every /v1 request."""
    if not plaintext.startswith(KEY_PREFIX):  # a JWT or someone's OpenAI key: no lookup needed
        raise unauthorized("invalid API key", code="invalid_api_key")
    key_hash = hash_key(plaintext)
    ctx = await key_cache.get(redis, key_hash)
    if ctx is None:
        async with pool.acquire(timeout=5) as conn:
            ctx = await keys.find_active(conn, key_hash)
        if ctx is None:  # unknown and revoked look the same from outside
            raise unauthorized("invalid API key", code="invalid_api_key")
        await key_cache.put(redis, key_hash, ctx)
    return ctx
