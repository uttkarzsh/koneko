from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from asyncpg import UniqueViolationError

from konekogate.db import DbConn


@dataclass(slots=True, frozen=True)
class Project:
    id: UUID
    org_id: UUID
    name: str
    created_at: datetime


async def insert(conn: DbConn, org_id: UUID, name: str) -> Project | None:
    """None if the org already has a project with this name (unique (org_id, name))."""
    try:
        row = await conn.fetchrow(
            "insert into projects (org_id, name) values ($1, $2) "
            "returning id, org_id, name, created_at",
            org_id,
            name,
        )
    except UniqueViolationError:
        return None
    return Project(**dict(row.items())) if row else None


async def list_for_org(conn: DbConn, org_id: UUID) -> list[Project]:
    rows = await conn.fetch(
        "select id, org_id, name, created_at from projects where org_id = $1 order by created_at",
        org_id,
    )
    return [Project(**dict(r.items())) for r in rows]


async def org_id_of(conn: DbConn, project_id: UUID) -> UUID | None:
    """Which org owns this project, so callers can run require_role. Used by keys (B3)."""
    return await conn.fetchval("select org_id from projects where id = $1", project_id)
