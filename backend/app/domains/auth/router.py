"""Authentication (AD-1.1: 4 fixed roles, JWT; AD-9.1: rotating/revocable
refresh tokens; AD-9.2: Argon2id password hashing).

Scope of this first real implementation step: login, refresh (with rotation
+ reuse detection), logout, and /me. Per-endpoint RBAC enforcement
(AD-1.2..1.5, rbac_matrix.md) is the NEXT step, not yet built - every other
domain router stays a placeholder until that lands.

Refresh token transport: httpOnly + Secure + SameSite=Strict cookie, never
exposed to JS - keeps it out of reach of an XSS payload even though the
access token (short-lived, low blast radius) is returned in the JSON body
for the SPA to hold in memory and send as a Bearer header.
"""
from fastapi import APIRouter, Cookie, Depends, HTTPException, Response, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.audit import write_audit_log
from app.core.database import get_db
from app.core.deps import get_current_user
from app.core.rbac import require_roles
from app.core.security import (
    create_access_token,
    hash_password,
    issue_refresh_token,
    revoke_refresh_token,
    rotate_refresh_token,
    verify_password,
)
from app.models.enums import UserRole
from app.models.organization import AppUser

router = APIRouter(prefix="/auth", tags=["auth"])

REFRESH_COOKIE_NAME = "raqeeb_refresh"
REFRESH_COOKIE_PATH = "/api/v1/auth"


class LoginRequest(BaseModel):
    username: str
    password: str


class AccessTokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


class MeResponse(BaseModel):
    user_id: int
    username: str
    role: str
    zone_id: int | None


def _set_refresh_cookie(response: Response, raw_refresh_token: str) -> None:
    response.set_cookie(
        key=REFRESH_COOKIE_NAME,
        value=raw_refresh_token,
        httponly=True,
        secure=True,
        samesite="strict",
        path=REFRESH_COOKIE_PATH,
    )


@router.post("/login", response_model=AccessTokenResponse)
def login(body: LoginRequest, response: Response, db: Session = Depends(get_db)):
    user = db.query(AppUser).filter(AppUser.username == body.username).one_or_none()
    if user is None or not user.is_active or not verify_password(body.password, user.password_hash):
        # identical error for "no such user" and "wrong password" - never
        # reveal which one it was (username enumeration)
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid username or password")

    access_token = create_access_token(user.user_id, user.role.value)
    raw_refresh, _ = issue_refresh_token(db, user.user_id)
    db.commit()

    _set_refresh_cookie(response, raw_refresh)
    return AccessTokenResponse(access_token=access_token)


@router.post("/refresh", response_model=AccessTokenResponse)
def refresh(
    response: Response,
    db: Session = Depends(get_db),
    raqeeb_refresh: str | None = Cookie(default=None, alias=REFRESH_COOKIE_NAME),
):
    if raqeeb_refresh is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "No refresh token presented")

    result = rotate_refresh_token(db, raqeeb_refresh)
    if not result.ok:
        response.delete_cookie(REFRESH_COOKIE_NAME, path=REFRESH_COOKIE_PATH)
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, f"Refresh rejected: {result.reason}")

    user = db.get(AppUser, result.user_id)
    if user is None or not user.is_active:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "User not found or inactive")

    access_token = create_access_token(user.user_id, user.role.value)
    _set_refresh_cookie(response, result.raw_token)
    return AccessTokenResponse(access_token=access_token)


@router.post("/logout")
def logout(
    response: Response,
    db: Session = Depends(get_db),
    raqeeb_refresh: str | None = Cookie(default=None, alias=REFRESH_COOKIE_NAME),
):
    if raqeeb_refresh is not None:
        revoke_refresh_token(db, raqeeb_refresh, reason="logout")
    response.delete_cookie(REFRESH_COOKIE_NAME, path=REFRESH_COOKIE_PATH)
    return {"ok": True}


@router.get("/me", response_model=MeResponse)
def me(current_user: AppUser = Depends(get_current_user)):
    return MeResponse(
        user_id=current_user.user_id,
        username=current_user.username,
        role=current_user.role.value,
        zone_id=current_user.zone_id,
    )


# --- User management (rbac_matrix.md: "Manage users" - super_admin ONLY) ---

class UserCreate(BaseModel):
    username: str
    password: str
    role: UserRole
    zone_id: int | None = None


@router.post("/users", response_model=MeResponse, status_code=status.HTTP_201_CREATED)
def create_user(
    body: UserCreate,
    db: Session = Depends(get_db),
    current_user: AppUser = Depends(require_roles(UserRole.SUPER_ADMIN)),
):
    if db.query(AppUser).filter(AppUser.username == body.username).one_or_none() is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Username already exists")

    new_user = AppUser(
        username=body.username,
        password_hash=hash_password(body.password),
        role=body.role,
        zone_id=body.zone_id,
    )
    db.add(new_user)
    write_audit_log(
        db, current_user.user_id, "user_create", target_table="app_user",
        decision_context={"created_username": body.username, "role": body.role.value},
    )
    db.commit()
    db.refresh(new_user)
    return MeResponse(user_id=new_user.user_id, username=new_user.username, role=new_user.role.value, zone_id=new_user.zone_id)


class UserUpdate(BaseModel):
    is_active: bool | None = None
    zone_id: int | None = None


@router.patch("/users/{user_id}", response_model=MeResponse)
def update_user(
    user_id: int,
    body: UserUpdate,
    db: Session = Depends(get_db),
    current_user: AppUser = Depends(require_roles(UserRole.SUPER_ADMIN)),
):
    target = db.get(AppUser, user_id)
    if target is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found")

    changes = {}
    if body.is_active is not None:
        target.is_active = body.is_active
        changes["is_active"] = body.is_active
    if body.zone_id is not None:
        target.zone_id = body.zone_id
        changes["zone_id"] = body.zone_id

    write_audit_log(
        db, current_user.user_id, "user_update", target_table="app_user",
        target_id=target.user_id, decision_context=changes,
    )
    db.commit()
    db.refresh(target)
    return MeResponse(user_id=target.user_id, username=target.username, role=target.role.value, zone_id=target.zone_id)
