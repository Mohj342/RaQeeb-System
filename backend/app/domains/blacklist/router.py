"""Blacklist entries and composite-key matching (AD-2.1).

rbac_matrix.md rows implemented here:
  - View blacklist: security_officer, manager(read-only), super_admin;
    traffic_officer DENIED (explicit).
  - Add to blacklist: security_officer, super_admin; manager DENIED (1).
  - Receive blacklist-hit alerts (incl. suspected matches): security_officer,
    super_admin; manager DENIED (1), traffic_officer DENIED.
"""
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.audit import write_audit_log
from app.core.database import get_db
from app.core.rbac import require_roles
from app.models.blacklist import BlacklistEntry, BlacklistMatch
from app.models.enums import UserRole, VehicleType
from app.models.organization import AppUser

router = APIRouter(prefix="/blacklist", tags=["blacklist"])


@router.get("/")
def list_blacklist(
    db: Session = Depends(get_db),
    current_user: AppUser = Depends(
        require_roles(UserRole.SECURITY_OFFICER, UserRole.MANAGER, UserRole.SUPER_ADMIN)
    ),
):
    write_audit_log(db, current_user.user_id, "blacklist_view", target_table="blacklist_entry")
    db.commit()
    rows = db.query(BlacklistEntry).filter(BlacklistEntry.is_active.is_(True)).all()
    return [
        {
            "blacklist_id": r.blacklist_id,
            "governorate_code": r.governorate_code,
            "plate_number": r.plate_number,
            "reason": r.reason,
            "vehicle_type": r.vehicle_type.value if r.vehicle_type else None,
        }
        for r in rows
    ]


class BlacklistCreate(BaseModel):
    governorate_code: int
    plate_number: str
    reason: str | None = None
    vehicle_type: VehicleType | None = None


@router.post("/", status_code=status.HTTP_201_CREATED)
def add_to_blacklist(
    body: BlacklistCreate,
    db: Session = Depends(get_db),
    current_user: AppUser = Depends(require_roles(UserRole.SECURITY_OFFICER, UserRole.SUPER_ADMIN)),
):
    existing = (
        db.query(BlacklistEntry)
        .filter(
            BlacklistEntry.governorate_code == body.governorate_code,
            BlacklistEntry.plate_number == body.plate_number,
            BlacklistEntry.is_active.is_(True),
        )
        .one_or_none()
    )
    if existing is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "This governorate+plate combination is already blacklisted")

    entry = BlacklistEntry(
        governorate_code=body.governorate_code,
        plate_number=body.plate_number,
        reason=body.reason,
        vehicle_type=body.vehicle_type,
        added_by=current_user.user_id,
    )
    db.add(entry)
    write_audit_log(
        db, current_user.user_id, "blacklist_add", target_table="blacklist_entry",
        decision_context={"governorate_code": body.governorate_code, "plate_number": body.plate_number},
    )
    db.commit()
    db.refresh(entry)
    return {"blacklist_id": entry.blacklist_id}


@router.get("/alerts")
def blacklist_alerts(
    db: Session = Depends(get_db),
    current_user: AppUser = Depends(require_roles(UserRole.SECURITY_OFFICER, UserRole.SUPER_ADMIN)),
):
    """AD-2.4: suspected-partial matches are included, never dropped - the
    UI is responsible for rendering them visually distinct from confirmed.
    """
    write_audit_log(db, current_user.user_id, "blacklist_alerts_view", target_table="blacklist_match")
    db.commit()
    rows = db.query(BlacklistMatch).order_by(BlacklistMatch.matched_at.desc()).limit(100).all()
    return [
        {
            "match_id": r.match_id,
            "blacklist_id": r.blacklist_id,
            "match_type": r.match_type.value,
            "match_latency_ms": r.match_latency_ms,
            "matched_at": r.matched_at.isoformat() if r.matched_at else None,
        }
        for r in rows
    ]
