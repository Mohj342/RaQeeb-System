"""Incident detection fast path (AD-5.1).

rbac_matrix.md rows implemented here (all three are the deliberate AD-1.7
exception - every role, scoped by camera ZONE not by role):
  - Receive incident alerts (own camera zone): ALL roles.
  - Acknowledge incident alerts (logged): ALL roles.
  - Open incident clip link (no approval gate; access logged): ALL roles.
"""
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.core.audit import required_reason_query, write_audit_log
from app.core.database import get_db
from app.core.pagination import Page, page_params
from app.core.rbac import ALL_ROLES, require_roles
from app.models.cameras import Camera
from app.models.enums import IncidentStatus
from app.models.incidents import Incident, IncidentAck, IncidentClip
from app.models.organization import AppUser

router = APIRouter(prefix="/incidents", tags=["incidents"])


@router.get("/active")
def list_active_incidents(
    page: Page = Depends(page_params),
    db: Session = Depends(get_db),
    current_user: AppUser = Depends(require_roles(*ALL_ROLES)),
):
    """AD-1.7: everyone in the camera's ZONE gets it, regardless of role -
    so scoping is by the user's zone_id, not their role. A user with no
    fixed zone (e.g. a region-level manager or super_admin) sees all.
    """
    q = db.query(Incident).filter(Incident.status != IncidentStatus.CLOSED)
    if current_user.zone_id is not None:
        zone_camera_ids = [c.camera_id for c in db.query(Camera.camera_id).filter(Camera.zone_id == current_user.zone_id)]
        q = q.filter(Incident.camera_id.in_(zone_camera_ids))
    rows = page.apply(q.order_by(Incident.occurred_at.desc(), Incident.incident_id.desc())).all()
    return [
        {"incident_id": r.incident_id, "camera_id": r.camera_id, "status": r.status.value, "occurred_at": r.occurred_at.isoformat() if r.occurred_at else None}
        for r in rows
    ]


@router.post("/{incident_id}/ack", status_code=status.HTTP_201_CREATED)
def acknowledge_incident(
    incident_id: int,
    db: Session = Depends(get_db),
    current_user: AppUser = Depends(require_roles(*ALL_ROLES)),
):
    incident = db.get(Incident, incident_id)
    if incident is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Incident not found")

    ack = IncidentAck(incident_id=incident_id, user_id=current_user.user_id)
    db.add(ack)
    write_audit_log(db, current_user.user_id, "incident_ack", target_table="incident", target_id=incident_id)
    db.commit()
    db.refresh(ack)
    return {"ack_id": ack.ack_id}


@router.get("/{incident_id}/clip")
def get_incident_clip(
    incident_id: int,
    reason: str = Depends(required_reason_query),
    db: Session = Depends(get_db),
    current_user: AppUser = Depends(require_roles(*ALL_ROLES)),
):
    """AD-6.7: no approval gate - any of the 4 roles can open it - but
    every open is audit-logged, with a mandatory reason (spec item 1.4)."""
    clip = db.query(IncidentClip).filter(IncidentClip.incident_id == incident_id).one_or_none()
    if clip is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No clip for this incident")

    write_audit_log(db, current_user.user_id, "incident_clip_open", target_table="incident_clip",
                    target_id=clip.clip_id, reason=reason)
    db.commit()
    return {"clip_id": clip.clip_id, "low_res_link": clip.low_res_link}
