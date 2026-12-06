from datetime import UTC, datetime, timedelta
from uuid import UUID

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from starlette.concurrency import run_in_threadpool

from konekogate.config import Settings
from konekogate.errors import unauthorized

_ph = PasswordHasher()
_DUMMY_HASH = _ph.hash("timing-equalizer")


async def hash_password(password: str) -> str:
    # argon2 burns ~50 ms of CPU on purpose. On the event loop it would stall every request.
    return await run_in_threadpool(_ph.hash, password)


async def verify_password(stored_hash: str | None, password: str) -> bool:
    """Always runs one verify, even for unknown emails, so response time can't reveal
    which emails are registered."""
    try:
        ok = await run_in_threadpool(_ph.verify, stored_hash or _DUMMY_HASH, password)
    except (VerificationError, InvalidHashError):
        return False
    return ok and stored_hash is not None


def issue_access_token(user_id: UUID, settings: Settings) -> tuple[str, int]:
    now = datetime.now(UTC)
    ttl = settings.jwt_ttl_seconds
    claims = {"sub": str(user_id), "iat": now, "exp": now + timedelta(seconds=ttl)}
    # PyJWT types `key` with cryptography classes we don't install (RSA/EC unused): Unknown.
    token = jwt.encode(  # pyright: ignore[reportUnknownMemberType]
        claims, settings.jwt_secret.get_secret_value(), algorithm="HS256"
    )
    return token, ttl


def decode_access_token(token: str, settings: Settings) -> UUID:
    try:
        claims = jwt.decode(  # pyright: ignore[reportUnknownMemberType]
            token,
            settings.jwt_secret.get_secret_value(),
            algorithms=["HS256"],  # pinned: never trust the token's own "alg" header
            options={"require": ["exp", "iat", "sub"]},
        )
        return UUID(claims["sub"])
    except (jwt.PyJWTError, ValueError) as e:
        raise unauthorized("invalid or expired token") from e
