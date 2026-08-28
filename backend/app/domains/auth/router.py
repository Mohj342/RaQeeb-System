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

from app.core.database import get_db
from app.core.deps import get_current_user
from app.core.security import (
    create_access_token,
    issue_refresh_token,
    revoke_refresh_token,
    rotate_refresh_token,
    verify_password,
)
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
