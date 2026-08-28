"""Append-only audit log (AD-1.6).

rbac_matrix.md row: Access audit log - super_admin ONLY.
"""
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.rbac import require_roles
from app.models.audit import AuditLog
from app.models.enums import UserRole
from app.models.organization import AppUser

router = APIRouter(prefix="/audit", tags=["audit"])


@router.get("/")
def list_audit_log(
    limit: int = 200,
    db: Session = Depends(get_db),
    current_user: AppUser = Depends(require_roles(UserRole.SUPER_ADMIN)),
):
    rows = db.query(AuditLog).order_by(AuditLog.created_at.desc()).limit(min(limit, 1000)).all()
    return [
        {
            "audit_id": r.audit_id,
            "user_id": r.user_id,
            "action_type": r.action_type,
            "target_table": r.target_table,
            "target_id": r.target_id,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in rows
    ]
