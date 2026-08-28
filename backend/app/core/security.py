"""Password hashing (AD-9.2, Argon2id) and JWT access/refresh tokens (AD-9.1).

Access token: short-lived (15 min default), stateless JWT, carries user_id
and role - cheap to verify on every request, no DB hit needed.

Refresh token: opaque random string, NOT a JWT. The client holds the raw
value; the server stores only its SHA-256 hash (app.models.auth_tokens.
RefreshToken). This is what makes real revocation possible - deleting/
marking a DB row takes effect immediately, unlike a JWT which stays valid
until it expires no matter what the server does.
"""
import hashlib
import secrets
from datetime import datetime, timedelta, timezone

from jose import JWTError, jwt
from passlib.context import CryptContext
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.auth_tokens import RefreshToken

pwd_context = CryptContext(schemes=["argon2"], deprecated="auto")


def hash_password(raw_password: str) -> str:
    return pwd_context.hash(raw_password)


def verify_password(raw_password: str, password_hash: str) -> bool:
    return pwd_context.verify(raw_password, password_hash)


# ---------------------------------------------------------------------------
# Access token (JWT)
# ---------------------------------------------------------------------------

def create_access_token(user_id: int, role: str) -> str:
    now = datetime.now(timezone.utc)
    expire = now + timedelta(minutes=settings.jwt_access_expire_minutes)
    payload = {
        "sub": str(user_id),
        "role": role,
        "iat": now,
        "exp": expire,
        "type": "access",
    }
    return jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)


def decode_access_token(token: str) -> dict | None:
    """Returns the payload if valid, else None. Never raises."""
    try:
        payload = jwt.decode(token, settings.jwt_secret_key, algorithms=[settings.jwt_algorithm])
    except JWTError:
        return None
    if payload.get("type") != "access":
        return None
    return payload


# ---------------------------------------------------------------------------
# Refresh token (opaque, DB-backed, rotating)
# ---------------------------------------------------------------------------

def _hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _as_aware_utc(dt: datetime) -> datetime:
    """Some DB backends (SQLite, notably - used in tests; Postgres in prod
    keeps tzinfo via DateTime(timezone=True)) silently return a naive
    datetime even though it was written as UTC-aware. Comparing a naive and
    an aware datetime raises TypeError, so every value read back from the
    DB is normalized through here before comparison."""
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def issue_refresh_token(db: Session, user_id: int, family_id: str | None = None) -> tuple[str, RefreshToken]:
    """Creates a new refresh token row. Returns (raw_token_for_client, row).

    family_id is None on a fresh login (new family); passed through on
    rotation so every token in one login's chain shares it.
    """
    raw_token = secrets.token_urlsafe(48)
    now = datetime.now(timezone.utc)
    row = RefreshToken(
        user_id=user_id,
        family_id=family_id or RefreshToken.new_family_id(),
        token_hash=_hash_token(raw_token),
        expires_at=now + timedelta(days=settings.jwt_refresh_expire_days),
    )
    db.add(row)
    db.flush()  # populate row.refresh_token_id without committing
    return raw_token, row


class RefreshResult:
    def __init__(self, ok: bool, user_id: int | None = None, raw_token: str | None = None, reason: str | None = None):
        self.ok = ok
        self.user_id = user_id
        self.raw_token = raw_token
        self.reason = reason


def rotate_refresh_token(db: Session, raw_token: str) -> RefreshResult:
    """Validates a presented refresh token and, if valid, rotates it.

    Reuse detection: if the token's hash matches a row that is already
    revoked or already rotated (replaced_by_id set), that is proof the
    token was replayed after being superseded - revoke the WHOLE family
    (AD-9.1) and refuse.
    """
    token_hash = _hash_token(raw_token)
    row: RefreshToken | None = (
        db.query(RefreshToken).filter(RefreshToken.token_hash == token_hash).one_or_none()
    )
    if row is None:
        return RefreshResult(ok=False, reason="unknown_token")

    now = datetime.now(timezone.utc)

    if row.revoked_at is not None or row.replaced_by_id is not None:
        # reuse of an already-dead token -> assume theft, kill the family
        _revoke_family(db, row.family_id, reason="reuse_detected")
        db.commit()
        return RefreshResult(ok=False, reason="reuse_detected_family_revoked")

    if _as_aware_utc(row.expires_at) <= now:
        return RefreshResult(ok=False, reason="expired")

    new_raw, new_row = issue_refresh_token(db, row.user_id, family_id=row.family_id)
    row.revoked_at = now
    row.revoked_reason = "rotated"
    row.replaced_by_id = new_row.refresh_token_id
    db.commit()
    return RefreshResult(ok=True, user_id=row.user_id, raw_token=new_raw)


def revoke_refresh_token(db: Session, raw_token: str, reason: str = "logout") -> bool:
    token_hash = _hash_token(raw_token)
    row: RefreshToken | None = (
        db.query(RefreshToken).filter(RefreshToken.token_hash == token_hash).one_or_none()
    )
    if row is None or row.revoked_at is not None:
        return False
    row.revoked_at = datetime.now(timezone.utc)
    row.revoked_reason = reason
    db.commit()
    return True


def _revoke_family(db: Session, family_id: str, reason: str) -> int:
    now = datetime.now(timezone.utc)
    rows = db.query(RefreshToken).filter(
        RefreshToken.family_id == family_id, RefreshToken.revoked_at.is_(None)
    ).all()
    for r in rows:
        r.revoked_at = now
        r.revoked_reason = reason
    return len(rows)
