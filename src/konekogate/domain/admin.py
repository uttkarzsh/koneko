from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, EmailStr, Field, StringConstraints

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
