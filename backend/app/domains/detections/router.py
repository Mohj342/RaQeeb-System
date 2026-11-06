"""YOLO plate detections.

rbac_matrix.md row implemented here:
  - Filter/search detections by vehicle type (plate colour) within own
    visibility scope: ALL roles, zone-scoped the same way as violations
    (AD-1.2: traffic_officer sees only their own zone's cameras).
"""
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.pagination import Page, page_params
from app.core.rbac import ALL_ROLES, require_roles
from app.models.cameras import Camera
from app.models.detections import Detection
from app.models.enums import UserRole, VehicleType
from app.models.organization import AppUser

router = APIRouter(prefix="/detections", tags=["detections"])


@router.get("/")
def list_detections(
    vehicle_type: VehicleType | None = None,
    page: Page = Depends(page_params),
    db: Session = Depends(get_db),
    current_user: AppUser = Depends(require_roles(*ALL_ROLES)),
):
    q = db.query(Detection)
    if current_user.role == UserRole.TRAFFIC_OFFICER and current_user.zone_id is None:
        # AD-1.2: no zone -> no zone's data (previously: every zone)
        return []
    if current_user.role == UserRole.TRAFFIC_OFFICER:
        zone_camera_ids = [c.camera_id for c in db.query(Camera.camera_id).filter(Camera.zone_id == current_user.zone_id)]
        q = q.filter(Detection.camera_id.in_(zone_camera_ids))
    if vehicle_type is not None:
        q = q.filter(Detection.vehicle_type == vehicle_type)

    rows = page.apply(q.order_by(Detection.captured_at.desc(), Detection.detection_id.desc())).all()
    return [
        {
            "detection_id": r.detection_id,
            "camera_id": r.camera_id,
            "vehicle_type": r.vehicle_type.value if r.vehicle_type else None,
            "plate_color": r.plate_color.value if r.plate_color else None,
            "captured_at": r.captured_at.isoformat() if r.captured_at else None,
        }
        for r in rows
    ]
