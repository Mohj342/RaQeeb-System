"""Violation severity scoring (AD-4.1).

rbac_matrix.md rows implemented here:
  - View violations in own geographic zone: traffic_officer(own zone),
    manager(own region), super_admin(all); security_officer DENIED.
  - View region-wide reports/statistics: manager(own region), super_admin.
  - View severity-weight configuration: manager, super_admin.
  - Adjust severity-weight configuration: manager, super_admin - creates a
    NEW version (AD-4.4), never mutates a past one.
"""
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.pagination import Page, page_params
from app.core.rbac import require_roles
from app.models.enums import UserRole
from app.models.organization import AppUser, Zone
from app.models.violations import SeverityWeightConfig, Violation

router = APIRouter(prefix="/violations", tags=["violations"])


class ViolationOut(BaseModel):
    violation_id: int
    zone_id: int
    violation_type: str
    severity_score: float
    status: str

    model_config = ConfigDict(from_attributes=True)


def _visible_violations_query(db: Session, current_user: AppUser):
    q = db.query(Violation)
    if current_user.role == UserRole.TRAFFIC_OFFICER:
        # own geographic zone only (AD-1.2)
        q = q.filter(Violation.zone_id == current_user.zone_id)
    elif current_user.role == UserRole.MANAGER:
        # own region - every zone that shares the manager's own zone's region (AD-1.4)
        own_zone = db.get(Zone, current_user.zone_id) if current_user.zone_id else None
        if own_zone is not None:
            region_zone_ids = [
                z.zone_id for z in db.query(Zone.zone_id).filter(Zone.region == own_zone.region)
            ]
            q = q.filter(Violation.zone_id.in_(region_zone_ids))
    # super_admin: no filter, sees everything
    return q


@router.get("/", response_model=list[ViolationOut])
def list_violations(
    page: Page = Depends(page_params),
    db: Session = Depends(get_db),
    current_user: AppUser = Depends(
        require_roles(UserRole.TRAFFIC_OFFICER, UserRole.MANAGER, UserRole.SUPER_ADMIN)
    ),
):
    q = _visible_violations_query(db, current_user).order_by(
        Violation.severity_score.desc(), Violation.violation_id.desc())
    return page.apply(q).all()


@router.get("/region-report")
def region_report(
    db: Session = Depends(get_db),
    current_user: AppUser = Depends(require_roles(UserRole.MANAGER, UserRole.SUPER_ADMIN)),
):
    q = _visible_violations_query(db, current_user)
    total = q.count()
    by_status = dict(
        q.with_entities(Violation.status, func.count(Violation.violation_id)).group_by(Violation.status).all()
    )
    return {
        "total_violations": total,
        "by_status": {k.value: v for k, v in by_status.items()},
    }


@router.get("/severity-config")
def get_active_severity_config(
    db: Session = Depends(get_db),
    current_user: AppUser = Depends(require_roles(UserRole.MANAGER, UserRole.SUPER_ADMIN)),
):
    cfg = (
        db.query(SeverityWeightConfig)
        .filter(SeverityWeightConfig.is_active.is_(True))
        .order_by(SeverityWeightConfig.version_number.desc())
        .first()
    )
    if cfg is None:
        return None
    return {
        "weight_config_id": cfg.weight_config_id,
        "version_number": cfg.version_number,
        "weights": cfg.weights,
        "change_note": cfg.change_note,
    }


class SeverityConfigUpdate(BaseModel):
    weights: dict
    change_note: str | None = None


@router.post("/severity-config", status_code=status.HTTP_201_CREATED)
def create_severity_config_version(
    body: SeverityConfigUpdate,
    db: Session = Depends(get_db),
    current_user: AppUser = Depends(require_roles(UserRole.MANAGER, UserRole.SUPER_ADMIN)),
):
    """AD-4.3/AD-4.4: fixed values, HUMAN-REVIEWED, versioned - never mutates
    a past config, always appends a new one and stores which one preceded it.
    """
    previous = (
        db.query(SeverityWeightConfig)
        .filter(SeverityWeightConfig.is_active.is_(True))
        .order_by(SeverityWeightConfig.version_number.desc())
        .first()
    )
    next_version = (previous.version_number + 1) if previous else 1

    if previous is not None:
        previous.is_active = False

    new_cfg = SeverityWeightConfig(
        version_number=next_version,
        weights=body.weights,
        approved_by=current_user.user_id,
        previous_version_id=previous.weight_config_id if previous else None,
        change_note=body.change_note,
        is_active=True,
    )
    db.add(new_cfg)
    db.commit()
    db.refresh(new_cfg)
    return {"weight_config_id": new_cfg.weight_config_id, "version_number": new_cfg.version_number}
