"""Login throttling per username and per client IP (spec item 1.2).

Rule, evaluated before the password is checked:
  - username: failures inside the window, counted only AFTER the user's
    latest successful login. N failures -> locked until the latest
    failure + lockout minutes.
  - IP: the same, but a success does not reset it (otherwise an attacker
    holding one valid account could clear the counter for the whole IP).
Locked attempts are recorded as "locked" and do not count as failures, so
retrying during a lockout does not extend it.
"""
from datetime import datetime, timedelta, timezone

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.auth_tokens import LoginAttempt


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def _locked_until(db: Session, column, value, max_failures: int, now: datetime,
                  reset_on_success: bool) -> datetime | None:
    if value is None:
        return None
    window_start = now - timedelta(minutes=settings.login_window_minutes)
    q = db.query(LoginAttempt).filter(column == value, LoginAttempt.outcome == "failure",
                                      LoginAttempt.attempted_at >= window_start)
    if reset_on_success:
        last_success = (db.query(func.max(LoginAttempt.attempted_at))
                        .filter(column == value, LoginAttempt.outcome == "success").scalar())
        if last_success is not None:
            q = q.filter(LoginAttempt.attempted_at > last_success)
    count = q.count()
    if count < max_failures:
        return None
    latest = q.with_entities(func.max(LoginAttempt.attempted_at)).scalar()
    until = _aware(latest) + timedelta(minutes=settings.login_lockout_minutes)
    return until if now < until else None


def check_lockout(db: Session, username: str, ip: str | None) -> tuple[str, datetime] | None:
    """Returns ("user" | "ip", locked_until) when locked, else None."""
    now = datetime.now(timezone.utc)
    until = _locked_until(db, LoginAttempt.username, username,
                          settings.login_max_failures_per_user, now, reset_on_success=True)
    if until is not None:
        return "user", until
    until = _locked_until(db, LoginAttempt.ip_address, ip,
                          settings.login_max_failures_per_ip, now, reset_on_success=False)
    if until is not None:
        return "ip", until
    return None


def record_attempt(db: Session, username: str, ip: str | None, outcome: str) -> None:
    db.add(LoginAttempt(username=username[:100], ip_address=ip, outcome=outcome,
                        attempted_at=datetime.now(timezone.utc)))
