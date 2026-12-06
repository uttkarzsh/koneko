"""Org, member and project rules. Every function checks the caller's role first."""

from uuid import UUID

from konekogate.db import DbConn
from konekogate.db.repositories import orgs, projects, users
from konekogate.db.repositories.orgs import Member, OrgWithRole
from konekogate.db.repositories.projects import Project
from konekogate.errors import conflict, forbidden, not_found
from konekogate.services.access import require_role


async def create_org(conn: DbConn, user_id: UUID, name: str) -> OrgWithRole:
    return await orgs.create_with_owner(conn, name, user_id)  # any logged-in user may


async def list_orgs(conn: DbConn, user_id: UUID) -> list[OrgWithRole]:
    return await orgs.list_for_user(conn, user_id)


async def list_members(conn: DbConn, user_id: UUID, org_id: UUID) -> list[Member]:
    await require_role(conn, user_id, org_id, "member")
    return await orgs.list_members(conn, org_id)


async def add_member(conn: DbConn, user_id: UUID, org_id: UUID, email: str, role: str) -> Member:
    my_role = await require_role(conn, user_id, org_id, "admin")
    if role == "admin" and my_role != "owner":
        raise forbidden("only the owner can add admins")
    target = await users.get_by_email(conn, email)
    if target is None:
        raise not_found("no user with that email", code="user_not_found")
    member = await orgs.add_member(conn, org_id, target.id, role)
    if member is None:
        raise conflict("user is already a member of this org", code="already_member")
    return member


async def create_project(conn: DbConn, user_id: UUID, org_id: UUID, name: str) -> Project:
    await require_role(conn, user_id, org_id, "admin")
    project = await projects.insert(conn, org_id, name)
    if project is None:
        raise conflict("a project with that name already exists", code="project_exists")
    return project


async def list_projects(conn: DbConn, user_id: UUID, org_id: UUID) -> list[Project]:
    await require_role(conn, user_id, org_id, "member")
    return await projects.list_for_org(conn, org_id)
