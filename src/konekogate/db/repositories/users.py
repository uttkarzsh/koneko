from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from asyncpg import UniqueViolationError

from konekogate.db import DbConn


@dataclass(slots=True, frozen=True)
class User:
    id: UUID
    email: str
    password_hash: str
    created_at: datetime


_COLS = "id, email, password_hash, created_at"


async def insert(conn: DbConn, email: str, password_hash: str) -> User | None:
    """None if the email is taken. Insert-and-catch, not check-then-insert: no race."""
    try:
        row = await conn.fetchrow(
            f"insert into users (email, password_hash) values ($1, $2) returning {_COLS}",  # noqa: S608
            email,
            password_hash,
        )
    except UniqueViolationError:
        return None
    return User(**dict(row.items())) if row else None


async def get_by_email(conn: DbConn, email: str) -> User | None:
    # lower(email) = lower($1) matches the users_email_lower index
    row = await conn.fetchrow(
        f"select {_COLS} from users where lower(email) = lower($1)",  # noqa: S608
        email,
    )
    return User(**dict(row.items())) if row else None


async def get(conn: DbConn, user_id: UUID) -> User | None:
    row = await conn.fetchrow(f"select {_COLS} from users where id = $1", user_id)  # noqa: S608
    return User(**dict(row.items())) if row else None
