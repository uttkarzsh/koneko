from typing import Literal
from uuid import UUID

from konekogate.db import DbConn
from konekogate.errors import forbidden, not_found

Role = Literal["member", "admin", "owner"]
_RANK: dict[str, int] = {"member": 1, "admin": 2, "owner": 3}


async def require_role(conn: DbConn, user_id: UUID, org_id: UUID, min_role: Role) -> str:
    role: str | None = await conn.fetchval(
        "select role from memberships where org_id = $1 and user_id = $2", org_id, user_id
    )
    if role is None:
        raise not_found("org not found")  # not a member: don't even confirm it exists
    if _RANK[role] < _RANK[min_role]:
        raise forbidden(f"requires role {min_role} or higher")  # member, but not enough
    return role
