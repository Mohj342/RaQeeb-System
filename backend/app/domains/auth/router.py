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
from datetime import datetime, timezone

from fastapi import APIRouter, Cookie, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.audit import REASON_MAX_LENGTH, REASON_MIN_LENGTH, write_audit_log
from app.core.database import get_db
from app.core.deps import get_current_user
from app.core.login_throttle import check_lockout, record_attempt
from app.core.pagination import Page, page_params
from app.core.password_policy import enforce_password_policy
from app.core.rbac import require_roles
from app.core.request_context import current_client_ip
from app.core.security import (
    burn_password_check,
    create_access_token,
    hash_password,
    issue_refresh_token,
    revoke_all_user_tokens,
    revoke_refresh_token,
    rotate_refresh_token,
    verify_password,
)
from app.models.enums import UserRole
from app.models.organization import AppUser, Zone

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
    ip = current_client_ip()
    username = body.username[:100]

    # throttling is checked BEFORE the password, so a locked account costs
    # no Argon2 work and leaks nothing about the password (spec item 1.2)
    lock = check_lockout(db, username, ip)
    if lock is not None:
        scope, until = lock
        record_attempt(db, username, ip, "locked")
        write_audit_log(db, None, "login_locked", target_table="app_user",
                        decision_context={"username": username, "scope": scope,
                                          "locked_until": until.isoformat()})
        db.commit()
        retry_after = max(1, int((until - datetime.now(timezone.utc)).total_seconds()))
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS,
                            "Too many failed login attempts. Try again later.",
                            headers={"Retry-After": str(retry_after)})

    user = db.query(AppUser).filter(AppUser.username == username).one_or_none()
    if user is None:
        burn_password_check(body.password)  # equal timing, see security.py
    if user is None or not user.is_active or not verify_password(body.password, user.password_hash):
        record_attempt(db, username, ip, "failure")
        write_audit_log(db, user.user_id if user is not None else None, "login_failed",
                        target_table="app_user", target_id=user.user_id if user is not None else None,
                        decision_context={"username": username,
                                          "cause": "inactive" if user is not None and not user.is_active
                                          else "bad_credentials"})
        db.commit()
        # identical error for "no such user" and "wrong password" - never
        # reveal which one it was (username enumeration)
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid username or password")

    record_attempt(db, username, ip, "success")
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
    enforce_password_policy(body.password, body.username)
    if body.zone_id is not None:
        zone = db.get(Zone, body.zone_id)
        if zone is None or not zone.is_active:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Zone not found or inactive")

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


class UserOut(MeResponse):
    is_active: bool
    created_at: str | None


def _user_out(u: AppUser) -> UserOut:
    return UserOut(user_id=u.user_id, username=u.username, role=u.role.value, zone_id=u.zone_id,
                   is_active=u.is_active, created_at=u.created_at.isoformat() if u.created_at else None)


@router.get("/users", response_model=list[UserOut])
def list_users(
    role: UserRole | None = None,
    zone_id: int | None = None,
    is_active: bool | None = None,
    page: Page = Depends(page_params),
    db: Session = Depends(get_db),
    current_user: AppUser = Depends(require_roles(UserRole.SUPER_ADMIN)),
):
    q = db.query(AppUser)
    if role is not None:
        q = q.filter(AppUser.role == role)
    if zone_id is not None:
        q = q.filter(AppUser.zone_id == zone_id)
    if is_active is not None:
        q = q.filter(AppUser.is_active.is_(is_active))
    return [_user_out(u) for u in page.apply(q.order_by(AppUser.user_id)).all()]


@router.get("/users/{user_id}", response_model=UserOut)
def get_user(
    user_id: int,
    db: Session = Depends(get_db),
    current_user: AppUser = Depends(require_roles(UserRole.SUPER_ADMIN)),
):
    u = db.get(AppUser, user_id)
    if u is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found")
    return _user_out(u)


class UserUpdate(BaseModel):
    is_active: bool | None = None
    zone_id: int | None = None
    role: UserRole | None = None
    # spec 2.1: why the account is changed (mandatory when deactivating or
    # changing the role)
    reason: str | None = Field(default=None, max_length=REASON_MAX_LENGTH)


def _active_super_admins(db: Session) -> int:
    return db.query(AppUser).filter(AppUser.role == UserRole.SUPER_ADMIN, AppUser.is_active.is_(True)).count()


@router.patch("/users/{user_id}", response_model=UserOut)
def update_user(
    user_id: int,
    body: UserUpdate,
    db: Session = Depends(get_db),
    current_user: AppUser = Depends(require_roles(UserRole.SUPER_ADMIN)),
):
    """Edit, deactivate (never delete), change role or zone.

    Guards (spec 2.1): a super admin cannot deactivate or demote THEMSELF,
    and the last active super admin can never be deactivated or demoted -
    otherwise nobody could administer the system any more.
    Deactivation revokes every refresh token of the user immediately.
    """
    target = db.get(AppUser, user_id)
    if target is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found")

    deactivating = body.is_active is False and target.is_active
    role_change = body.role is not None and body.role != target.role
    if (deactivating or role_change) and len(" ".join((body.reason or "").split())) < REASON_MIN_LENGTH:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            f"A reason of at least {REASON_MIN_LENGTH} characters is required "
                            "to deactivate a user or change a role")

    losing_admin = target.role == UserRole.SUPER_ADMIN and target.is_active and (
        deactivating or (role_change and body.role != UserRole.SUPER_ADMIN))
    if losing_admin and target.user_id == current_user.user_id:
        raise HTTPException(status.HTTP_409_CONFLICT, "You cannot deactivate or demote your own account")
    if losing_admin and _active_super_admins(db) <= 1:
        raise HTTPException(status.HTTP_409_CONFLICT, "The last active super admin cannot be deactivated or demoted")

    if body.zone_id is not None:
        zone = db.get(Zone, body.zone_id)
        if zone is None or not zone.is_active:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Zone not found or inactive")

    changes: dict = {}
    if body.is_active is not None and body.is_active != target.is_active:
        changes["is_active"] = {"from": target.is_active, "to": body.is_active}
        target.is_active = body.is_active
    if body.zone_id is not None and body.zone_id != target.zone_id:
        changes["zone_id"] = {"from": target.zone_id, "to": body.zone_id}
        target.zone_id = body.zone_id
    if role_change:
        changes["role"] = {"from": target.role.value, "to": body.role.value}
        target.role = body.role
    if deactivating:
        changes["refresh_tokens_revoked"] = revoke_all_user_tokens(db, target.user_id, reason="deactivated")

    if changes:
        write_audit_log(
            db, current_user.user_id, "user_update", target_table="app_user",
            target_id=target.user_id, decision_context=changes,
            reason=" ".join(body.reason.split()) if body.reason else None,
        )
    db.commit()
    db.refresh(target)
    return _user_out(target)


# --- Passwords (spec item 1.2) ---
# Both paths revoke EVERY refresh token of the user: whoever held a session
# before the change (possibly the attacker the change is meant to lock out)
# loses it at the next refresh, within one access-token lifetime (15 min).

class PasswordChange(BaseModel):
    current_password: str = Field(max_length=256)
    new_password: str = Field(max_length=256)


@router.post("/change-password")
def change_password(
    body: PasswordChange,
    response: Response,
    db: Session = Depends(get_db),
    current_user: AppUser = Depends(get_current_user),
):
    if not verify_password(body.current_password, current_user.password_hash):
        write_audit_log(db, current_user.user_id, "password_change_failed", target_table="app_user",
                        target_id=current_user.user_id, decision_context={"cause": "wrong_current_password"})
        db.commit()
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Current password is incorrect")
    if body.new_password == body.current_password:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "New password must differ from the current one")
    enforce_password_policy(body.new_password, current_user.username)

    current_user.password_hash = hash_password(body.new_password)
    revoked = revoke_all_user_tokens(db, current_user.user_id, reason="password_change")
    write_audit_log(db, current_user.user_id, "password_change", target_table="app_user",
                    target_id=current_user.user_id, decision_context={"refresh_tokens_revoked": revoked})
    db.commit()
    response.delete_cookie(REFRESH_COOKIE_NAME, path=REFRESH_COOKIE_PATH)
    return {"ok": True, "relogin_required": True}


class PasswordReset(BaseModel):
    new_password: str = Field(max_length=256)
    reason: str = Field(min_length=REASON_MIN_LENGTH, max_length=REASON_MAX_LENGTH)


@router.post("/users/{user_id}/reset-password")
def reset_password(
    user_id: int,
    body: PasswordReset,
    db: Session = Depends(get_db),
    current_user: AppUser = Depends(require_roles(UserRole.SUPER_ADMIN)),
):
    target = db.get(AppUser, user_id)
    if target is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found")
    enforce_password_policy(body.new_password, target.username)

    target.password_hash = hash_password(body.new_password)
    revoked = revoke_all_user_tokens(db, target.user_id, reason="password_reset")
    write_audit_log(db, current_user.user_id, "password_reset", target_table="app_user",
                    target_id=target.user_id, decision_context={"refresh_tokens_revoked": revoked},
                    reason=" ".join(body.reason.split()))
    db.commit()
    return {"ok": True, "refresh_tokens_revoked": revoked}
