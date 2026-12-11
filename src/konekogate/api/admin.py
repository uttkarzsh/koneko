"""Control plane. Thin routes: parse, call a service, shape the response."""

from dataclasses import asdict
from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Query

from konekogate.deps import Conn, CurrentUser, ResourcesDep
from konekogate.domain.admin import (
    KeyCreatedOut,
    KeyIn,
    KeyOut,
    KeyPatch,
    MemberIn,
    MemberOut,
    OrgIn,
    OrgOut,
    ProjectIn,
    ProjectOut,
)
from konekogate.errors import bad_request
from konekogate.services import keys as key_service
from konekogate.services import logs as log_service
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


# --- api keys ---


@router.post("/projects/{project_id}/keys", status_code=201)
async def create_key(
    project_id: UUID, body: KeyIn, user_id: CurrentUser, conn: Conn
) -> KeyCreatedOut:
    limits = (body.rpm_limit, body.tpm_limit, body.max_concurrency)
    key, plaintext = await key_service.create_key(conn, user_id, project_id, body.name, limits)
    return KeyCreatedOut(**asdict(key), key=plaintext)


@router.get("/projects/{project_id}/keys")
async def list_keys(project_id: UUID, user_id: CurrentUser, conn: Conn) -> list[KeyOut]:
    found = await key_service.list_keys(conn, user_id, project_id)
    return [KeyOut.model_validate(k, from_attributes=True) for k in found]


@router.patch("/keys/{key_id}")
async def update_key(
    key_id: UUID, body: KeyPatch, user_id: CurrentUser, conn: Conn, res: ResourcesDep
) -> KeyOut:
    if not body.model_fields_set:
        raise bad_request("send at least one field to change", code="empty_patch")
    key = await key_service.update_key(
        conn,
        res.redis,
        user_id,
        key_id,
        body.name,
        body.rpm_limit,
        body.tpm_limit,
        body.max_concurrency,
    )
    return KeyOut.model_validate(key, from_attributes=True)


@router.delete("/keys/{key_id}")
async def revoke_key(key_id: UUID, user_id: CurrentUser, conn: Conn, res: ResourcesDep) -> KeyOut:
    key = await key_service.revoke_key(conn, res.redis, user_id, key_id)
    return KeyOut.model_validate(key, from_attributes=True)


# --- logs ---


@router.get("/orgs/{org_id}/logs")
async def search_logs(
    org_id: UUID,
    user_id: CurrentUser,
    conn: Conn,
    res: ResourcesDep,
    status: int | None = None,
    model: str | None = None,
    key_id: UUID | None = None,
    error_code: str | None = None,
    since: datetime | None = None,
    size: Annotated[int, Query(ge=1, le=200)] = 50,
    after: str | None = None,
) -> dict[str, Any]:
    """Newest first. Pass `next` back as `after` for the next page."""
    found, cursor = await log_service.search_org_logs(
        conn,
        res.es,
        user_id,
        org_id,
        status=status,
        model=model,
        key_id=key_id,
        error_code=error_code,
        since=since,
        size=size,
        after=after,
    )
    return {"data": found, "next": cursor}
