from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from asyncpg import UniqueViolationError

from konekogate.db import DbConn


@dataclass(slots=True, frozen=True)
class OrgWithRole:
    id: UUID
    name: str
    monthly_token_quota: int
    role: str
    created_at: datetime


@dataclass(slots=True, frozen=True)
class Member:
    user_id: UUID
    email: str
    role: str
    created_at: datetime


async def create_with_owner(conn: DbConn, name: str, owner_id: UUID) -> OrgWithRole:
    # One transaction: a crash between the two inserts must not leave an org nobody owns.
    async with conn.transaction():
        row = await conn.fetchrow(
            "insert into orgs (name) values ($1) "
            "returning id, name, monthly_token_quota, created_at",
            name,
        )
        if row is None:
            raise RuntimeError("insert into orgs returned no row")
        await conn.execute(
            "insert into memberships (org_id, user_id, role) values ($1, $2, 'owner')",
            row["id"],
            owner_id,
        )
    return OrgWithRole(**dict(row.items()), role="owner")


async def list_for_user(conn: DbConn, user_id: UUID) -> list[OrgWithRole]:
    rows = await conn.fetch(
        """
        select o.id, o.name, o.monthly_token_quota, m.role, o.created_at
        from memberships m
        join orgs o on o.id = m.org_id
        where m.user_id = $1
        order by o.created_at
        """,
        user_id,
    )
    return [OrgWithRole(**dict(r.items())) for r in rows]


async def list_members(conn: DbConn, org_id: UUID) -> list[Member]:
    rows = await conn.fetch(
        """
        select m.user_id, u.email, m.role, m.created_at
        from memberships m
        join users u on u.id = m.user_id
        where m.org_id = $1
        order by m.created_at
        """,
        org_id,
    )
    return [Member(**dict(r.items())) for r in rows]


async def add_member(conn: DbConn, org_id: UUID, user_id: UUID, role: str) -> Member | None:
    """None if the user is already a member (the (org_id, user_id) primary key)."""
    try:
        row = await conn.fetchrow(
            """
            with ins as (
              insert into memberships (org_id, user_id, role) values ($1, $2, $3)
              returning user_id, role, created_at
            )
            select ins.user_id, u.email, ins.role, ins.created_at
            from ins join users u on u.id = ins.user_id
            """,
            org_id,
            user_id,
            role,
        )
    except UniqueViolationError:
        return None
    return Member(**dict(row.items())) if row else None
