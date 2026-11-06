"""AD-1.6 - mandatory append-only audit log for every security-relevant
action. One helper so every endpoint that needs to log does it the same way.

ip_address is taken from the request context (set by
RequestContextMiddleware), so every event carries it without the caller
passing it. System events (no request, e.g. a background job) get None.
"""
from fastapi import Body, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.core.request_context import current_client_ip
from app.models.audit import AuditLog

REASON_MIN_LENGTH = 5
REASON_MAX_LENGTH = 500


def write_audit_log(
    db: Session,
    user_id: int | None,
    action_type: str,
    target_table: str | None = None,
    target_id: int | None = None,
    decision_context: dict | None = None,
    reason: str | None = None,
) -> AuditLog:
    row = AuditLog(
        user_id=user_id,
        action_type=action_type,
        target_table=target_table,
        target_id=target_id,
        decision_context=decision_context,
        reason=reason,
        ip_address=current_client_ip(),
    )
    db.add(row)
    return row


def _clean_reason(reason: str) -> str:
    cleaned = " ".join(reason.split())
    if len(cleaned) < REASON_MIN_LENGTH:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            f"A reason of at least {REASON_MIN_LENGTH} characters is required")
    return cleaned


def required_reason_query(
    reason: str = Query(..., min_length=REASON_MIN_LENGTH, max_length=REASON_MAX_LENGTH,
                        description="Why this sensitive data is being accessed (stored in the audit log)"),
) -> str:
    """Mandatory justification for a sensitive GET (spec item 1.4)."""
    return _clean_reason(reason)


def required_reason_body(
    reason: str = Body(..., embed=True, min_length=REASON_MIN_LENGTH, max_length=REASON_MAX_LENGTH,
                       description="Why this sensitive action is taken (stored in the audit log)"),
) -> str:
    """Mandatory justification for a sensitive POST/PATCH (spec item 1.4)."""
    return _clean_reason(reason)
