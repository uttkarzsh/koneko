from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field, StringConstraints

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


class RegisterIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=256)


class LoginIn(BaseModel):
    email: EmailStr
    password: str


class TokenOut(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"  # noqa: S105  (OAuth token type, not a secret)
    expires_in: int


class UserOut(BaseModel):
    id: UUID
    email: str
    created_at: datetime


# --- orgs and members ---


class OrgIn(BaseModel):
    name: Name


class OrgOut(BaseModel):
    id: UUID
    name: str
    monthly_token_quota: int
    role: str  # the caller's role in this org
    created_at: datetime


class MemberIn(BaseModel):
    email: EmailStr
    role: Literal["admin", "member"] = "member"  # an org has exactly one owner: its creator


class MemberOut(BaseModel):
    user_id: UUID
    email: str
    role: str
    created_at: datetime


# --- projects ---


class ProjectIn(BaseModel):
    name: Name


class ProjectOut(BaseModel):
    id: UUID
    org_id: UUID
    name: str
    created_at: datetime


# --- api keys ---

Rpm = Annotated[int, Field(ge=1, le=10_000)]
Tpm = Annotated[int, Field(ge=1, le=10_000_000)]
Concurrency = Annotated[int, Field(ge=1, le=100)]


class KeyIn(BaseModel):
    name: Name
    rpm_limit: Rpm = 60
    tpm_limit: Tpm = 40_000
    max_concurrency: Concurrency = 4


class KeyPatch(BaseModel):
    # forbid: a typo like {"rpm": 10} must be a 400, not a silent no-op that returns 200
    model_config = ConfigDict(extra="forbid")

    name: Name | None = None
    rpm_limit: Rpm | None = None
    tpm_limit: Tpm | None = None
    max_concurrency: Concurrency | None = None


class KeyOut(BaseModel):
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


class KeyCreatedOut(KeyOut):
    key: str  # the full plaintext key: in this one response, and nowhere else, ever
