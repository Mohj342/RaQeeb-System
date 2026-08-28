"""Cameras, model versions, threshold configs.

rbac_matrix.md rows implemented here:
  - View live tracking: security_officer, super_admin; manager DENIED (1),
    traffic_officer DENIED. NOTE: no live video-tracking pipeline exists
    yet - this returns real camera POSITIONS from the DB (a legitimate,
    correctly-gated subset), not live tracks; documented here rather than
    silently implied to be more than it is.
  - Adjust confidence thresholds (plate / incident-internal / incident-
    medical): super_admin ONLY (manager DENIED (1)). No separate "view"
    row exists in the matrix for thresholds, so viewing is gated the same
    (super_admin only) as the conservative reading of that row.
"""
from fastapi import APIRouter, Depends, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.rbac import require_roles
from app.models.cameras import Camera, ThresholdConfig
from app.models.enums import ThresholdModule, UserRole
from app.models.organization import AppUser

router = APIRouter(prefix="/cameras", tags=["cameras"])


@router.get("/live-tracking")
def live_tracking(
    db: Session = Depends(get_db),
    current_user: AppUser = Depends(require_roles(UserRole.SECURITY_OFFICER, UserRole.SUPER_ADMIN)),
):
    cams = db.query(Camera).filter(Camera.is_active.is_(True)).all()
    return {
        "note": "positions only - live video/track streaming is not implemented yet",
        "cameras": [
            {"camera_id": c.camera_id, "zone_id": c.zone_id, "latitude": float(c.latitude), "longitude": float(c.longitude)}
            for c in cams
        ],
    }


@router.get("/threshold-config")
def list_threshold_configs(
    db: Session = Depends(get_db),
    current_user: AppUser = Depends(require_roles(UserRole.SUPER_ADMIN)),
):
    rows = db.query(ThresholdConfig).filter(ThresholdConfig.is_active.is_(True)).all()
    return [
        {
            "threshold_config_id": r.threshold_config_id,
            "module": r.module.value,
            "auto_pass_threshold": float(r.auto_pass_threshold),
            "gray_zone_low": float(r.gray_zone_low),
        }
        for r in rows
    ]


class ThresholdConfigCreate(BaseModel):
    module: ThresholdModule
    auto_pass_threshold: float
    gray_zone_low: float


@router.post("/threshold-config", status_code=status.HTTP_201_CREATED)
def create_threshold_config(
    body: ThresholdConfigCreate,
    db: Session = Depends(get_db),
    current_user: AppUser = Depends(require_roles(UserRole.SUPER_ADMIN)),
):
    """AD-2.7: independently versioned per module - deactivate the current
    active row for that module, insert the new one active."""
    db.query(ThresholdConfig).filter(
        ThresholdConfig.module == body.module, ThresholdConfig.is_active.is_(True)
    ).update({"is_active": False})

    row = ThresholdConfig(
        module=body.module,
        auto_pass_threshold=body.auto_pass_threshold,
        gray_zone_low=body.gray_zone_low,
        created_by=current_user.user_id,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return {"threshold_config_id": row.threshold_config_id}
