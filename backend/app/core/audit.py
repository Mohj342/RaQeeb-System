"""AD-1.6 - mandatory append-only audit log for every security-relevant
action. One helper so every endpoint that needs to log does it the same way.
"""
from sqlalchemy.orm import Session

from app.models.audit import AuditLog


def write_audit_log(
    db: Session,
    user_id: int | None,
    action_type: str,
    target_table: str | None = None,
    target_id: int | None = None,
    decision_context: dict | None = None,
) -> AuditLog:
    row = AuditLog(
        user_id=user_id,
        action_type=action_type,
        target_table=target_table,
        target_id=target_id,
        decision_context=decision_context,
    )
    db.add(row)
    return row
