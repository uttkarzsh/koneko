"""Control plane. Thin routes: parse, call a service, shape the response."""

from uuid import UUID

from fastapi import APIRouter

from konekogate.deps import Conn, CurrentUser
from konekogate.domain.admin import (
    MemberIn,
    MemberOut,
    OrgIn,
    OrgOut,
    ProjectIn,
    ProjectOut,
)
from konekogate.services import orgs as org_service

router = APIRouter(prefix="/admin", tags=["admin"])


# --- orgs ---


@router.post("/orgs", status_code=201)
async def create_org(body: OrgIn, user_id: CurrentUser, conn: Conn) -> OrgOut:
    org = await org_service.create_org(conn, user_id, body.name)
    return OrgOut.model_validate(org, from_attributes=True)


@router.get("/orgs")
async def list_orgs(user_id: CurrentUser, conn: Conn) -> list[OrgOut]:
    found = await org_service.list_orgs(conn, user_id)
    return [OrgOut.model_validate(o, from_attributes=True) for o in found]


# --- members ---


@router.get("/orgs/{org_id}/members")
async def list_members(org_id: UUID, user_id: CurrentUser, conn: Conn) -> list[MemberOut]:
    found = await org_service.list_members(conn, user_id, org_id)
    return [MemberOut.model_validate(m, from_attributes=True) for m in found]


@router.post("/orgs/{org_id}/members", status_code=201)
async def add_member(org_id: UUID, body: MemberIn, user_id: CurrentUser, conn: Conn) -> MemberOut:
    member = await org_service.add_member(conn, user_id, org_id, body.email, body.role)
    return MemberOut.model_validate(member, from_attributes=True)


# --- projects ---


@router.post("/orgs/{org_id}/projects", status_code=201)
async def create_project(
    org_id: UUID, body: ProjectIn, user_id: CurrentUser, conn: Conn
) -> ProjectOut:
    project = await org_service.create_project(conn, user_id, org_id, body.name)
    return ProjectOut.model_validate(project, from_attributes=True)


@router.get("/orgs/{org_id}/projects")
async def list_projects(org_id: UUID, user_id: CurrentUser, conn: Conn) -> list[ProjectOut]:
    found = await org_service.list_projects(conn, user_id, org_id)
    return [ProjectOut.model_validate(p, from_attributes=True) for p in found]
