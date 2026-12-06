from fastapi import APIRouter

from konekogate.db.repositories import users
from konekogate.deps import Conn, CurrentUser, SettingsDep
from konekogate.domain.admin import LoginIn, RegisterIn, TokenOut, UserOut
from konekogate.errors import conflict, unauthorized
from konekogate.services.auth import hash_password, issue_access_token, verify_password

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/register", status_code=201)
async def register(body: RegisterIn, conn: Conn) -> UserOut:
    user = await users.insert(conn, body.email, await hash_password(body.password))
    if user is None:
        raise conflict("email already registered", code="email_taken")
    return UserOut(id=user.id, email=user.email, created_at=user.created_at)


@router.post("/login")
async def login(body: LoginIn, conn: Conn, settings: SettingsDep) -> TokenOut:
    user = await users.get_by_email(conn, body.email)
    ok = await verify_password(user.password_hash if user else None, body.password)
    if user is None or not ok:
        raise unauthorized("incorrect email or password")  # same message either way
    token, ttl = issue_access_token(user.id, settings)
    return TokenOut(access_token=token, expires_in=ttl)


@router.get("/me")
async def me(user_id: CurrentUser, conn: Conn) -> UserOut:
    user = await users.get(conn, user_id)
    if user is None:
        raise unauthorized("user no longer exists")
    return UserOut(id=user.id, email=user.email, created_at=user.created_at)
