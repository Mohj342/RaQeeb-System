"""Refresh-token store (AD-9.1).

A JWT access token alone cannot be revoked before its own expiry, so it is
kept short-lived (15 min, app.core.config.settings.jwt_access_expire_minutes)
and paired with a server-managed refresh token that CAN be revoked instantly.

Rotation + reuse detection:
  - Every refresh issues a brand-new refresh token and marks the presented
    one "rotated" (replaced_by_id set). The raw token is never stored - only
    its SHA-256 hash, so a DB read alone can never yield a usable token.
  - All refresh tokens born from one login share a family_id. If a token
    that is already revoked or already rotated is presented again, that is
    proof of theft/replay - the ENTIRE family is revoked immediately
    (family-invalidation), not just the one token.
"""
import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


class RefreshToken(Base):
    __tablename__ = "refresh_token"

    refresh_token_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("app_user.user_id"), nullable=False, index=True)

    # groups every token descended from one login - the unit of revocation
    # on reuse detection
    family_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)

    # sha256 hex digest of the raw token - the raw value is only ever seen
    # once, at issue time, by the client. Never persisted.
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)

    issued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_reason: Mapped[str | None] = mapped_column(String(50), nullable=True)  # "logout" | "reuse_detected" | "rotated"

    # set the moment this token is rotated - its own successor's id
    replaced_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("refresh_token.refresh_token_id"), nullable=True
    )

    user: Mapped["AppUser"] = relationship()  # noqa: F821

    @staticmethod
    def new_family_id() -> str:
        return str(uuid.uuid4())

    @property
    def is_usable(self) -> bool:
        expires_at = self.expires_at
        if expires_at.tzinfo is None:  # SQLite drops tzinfo on read-back; Postgres keeps it
            from datetime import timezone as _tz
            expires_at = expires_at.replace(tzinfo=_tz.utc)
        return self.revoked_at is None and self.replaced_by_id is None and expires_at > _utcnow()


class LoginAttempt(Base):
    """Every login attempt, for throttling (spec item 1.2).

    Kept in the database rather than in process memory so a lockout
    survives a server restart. outcome: "success" | "failure" | "locked"
    ("locked" = refused without checking the password; it does not count
    towards a new lockout, so a locked account is not extended forever by
    the attacker's own retries).
    """
    __tablename__ = "login_attempt"

    attempt_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    ip_address: Mapped[str | None] = mapped_column(String(45), nullable=True, index=True)
    outcome: Mapped[str] = mapped_column(String(10), nullable=False)
    attempted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False, index=True
    )


def _utcnow() -> datetime:
    from datetime import timezone
    return datetime.now(timezone.utc)
