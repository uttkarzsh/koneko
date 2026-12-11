from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from konekogate.db import DbConn


@dataclass(slots=True, frozen=True)
class ApiKey:
    id: UUID
    project_id: UUID
    name: str
    prefix: str
    rpm_limit: int
    tpm_limit: int
    max_concurrency: int
    revoked_at: datetime | None
    last_used_at: datetime | None
    created_at: datetime


# Never key_hash: it stays in the database and is only ever compared, never returned.
_COLS = (
    "id, project_id, name, prefix, rpm_limit, tpm_limit, max_concurrency, "
    "revoked_at, last_used_at, created_at"
)


async def insert(
    conn: DbConn,
    project_id: UUID,
    name: str,
    prefix: str,
    key_hash: bytes,
    limits: tuple[int, int, int],
) -> ApiKey:
    rpm, tpm, concurrency = limits
    row = await conn.fetchrow(
        f"""
        insert into api_keys (project_id, name, prefix, key_hash,
                              rpm_limit, tpm_limit, max_concurrency)
        values ($1, $2, $3, $4, $5, $6, $7)
        returning {_COLS}
        """,  # noqa: S608  (_COLS is a constant, values are bound parameters)
        project_id,
        name,
        prefix,
        key_hash,
        rpm,
        tpm,
        concurrency,
    )
    if row is None:
        raise RuntimeError("insert into api_keys returned no row")
    return ApiKey(**dict(row.items()))


async def list_for_project(conn: DbConn, project_id: UUID) -> list[ApiKey]:
    rows = await conn.fetch(
        f"select {_COLS} from api_keys where project_id = $1 order by created_at",  # noqa: S608
        project_id,
    )
    return [ApiKey(**dict(r.items())) for r in rows]


async def org_id_of(conn: DbConn, key_id: UUID) -> UUID | None:
    """Which org owns this key (through its project), so callers can run require_role."""
    return await conn.fetchval(
        "select p.org_id from api_keys k join projects p on p.id = k.project_id where k.id = $1",
        key_id,
    )


async def update(
    conn: DbConn,
    key_id: UUID,
    name: str | None,
    rpm: int | None,
    tpm: int | None,
    concurrency: int | None,
) -> ApiKey | None:
    """PATCH semantics: a None argument keeps the current value. None if revoked."""
    row = await conn.fetchrow(
        f"""
        update api_keys set
          name = coalesce($2, name),
          rpm_limit = coalesce($3, rpm_limit),
          tpm_limit = coalesce($4, tpm_limit),
          max_concurrency = coalesce($5, max_concurrency)
        where id = $1 and revoked_at is null
        returning {_COLS}
        """,  # noqa: S608
        key_id,
        name,
        rpm,
        tpm,
        concurrency,
    )
    return ApiKey(**dict(row.items())) if row else None


async def revoke(conn: DbConn, key_id: UUID) -> ApiKey | None:
    """Soft delete. coalesce keeps the first revocation time if called twice (idempotent)."""
    row = await conn.fetchrow(
        f"""
        update api_keys set revoked_at = coalesce(revoked_at, now())
        where id = $1
        returning {_COLS}
        """,  # noqa: S608
        key_id,
    )
    return ApiKey(**dict(row.items())) if row else None


@dataclass(slots=True, frozen=True)
class KeyContext:
    """Everything the data plane needs to know about a caller."""

    key_id: UUID
    org_id: UUID
    rpm_limit: int
    tpm_limit: int
    max_concurrency: int


async def find_active(conn: DbConn, key_hash: bytes) -> KeyContext | None:
    row = await conn.fetchrow(
        """
        select k.id as key_id, p.org_id, k.rpm_limit, k.tpm_limit, k.max_concurrency
        from api_keys k join projects p on p.id = k.project_id
        where k.key_hash = $1 and k.revoked_at is null
        """,
        key_hash,
    )
    return KeyContext(**dict(row.items())) if row else None


async def hash_of(conn: DbConn, key_id: UUID) -> bytes | None:
    """Only for building the cache key when a key changes. Never returned by the API."""
    return await conn.fetchval("select key_hash from api_keys where id = $1", key_id)
