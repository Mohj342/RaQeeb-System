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
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit, urlunsplit

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.audit import required_reason_body, write_audit_log
from app.core.edge_auth import require_edge_key
from app.core.database import get_db
from app.core.pagination import Page, page_params
from app.core.rbac import require_roles
from app.models.cameras import Camera, ThresholdConfig
from app.models.enums import LocationSensitivity, ThresholdModule, UserRole
from app.models.organization import AppUser, Zone

router = APIRouter(prefix="/cameras", tags=["cameras"])


@router.get("/live-tracking")
def live_tracking(
    page: Page = Depends(page_params),
    db: Session = Depends(get_db),
    current_user: AppUser = Depends(require_roles(UserRole.SECURITY_OFFICER, UserRole.SUPER_ADMIN)),
):
    cams = page.apply(db.query(Camera).filter(Camera.is_active.is_(True)).order_by(Camera.camera_id)).all()
    return {
        "note": "positions only - live video/track streaming is not implemented yet",
        "cameras": [
            {"camera_id": c.camera_id, "zone_id": c.zone_id, "latitude": float(c.latitude), "longitude": float(c.longitude)}
            for c in cams
        ],
    }


def _aware(dt: datetime | None) -> datetime | None:
    return dt if dt is None or dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _threshold_out(r: ThresholdConfig, now: datetime, in_effect_ids: set[int]) -> dict:
    eff = _aware(r.effective_from)
    if not r.is_active:
        state = "cancelled_or_superseded_manually"
    elif r.threshold_config_id in in_effect_ids:
        state = "in_effect"
    elif eff is not None and eff > now:
        state = "scheduled"
    else:
        state = "superseded"
    return {
        "threshold_config_id": r.threshold_config_id,
        "module": r.module.value,
        "auto_pass_threshold": float(r.auto_pass_threshold),
        "gray_zone_low": float(r.gray_zone_low),
        "effective_from": eff.isoformat() if eff else None,
        "created_by": r.created_by,
        "is_active": r.is_active,
        "state": state,
    }


def _in_effect(db: Session, now: datetime) -> dict:
    """module -> the row in effect now: latest effective_from <= now among
    non-cancelled rows (same rule as plate_reads.service.active_plate_threshold)."""
    out = {}
    for r in (db.query(ThresholdConfig).filter(ThresholdConfig.is_active.is_(True))
              .order_by(ThresholdConfig.effective_from.desc(), ThresholdConfig.threshold_config_id.desc())):
        eff = _aware(r.effective_from)
        if eff is not None and eff <= now and r.module not in out:
            out[r.module] = r
    return out


@router.get("/threshold-config")
def list_threshold_configs(
    db: Session = Depends(get_db),
    current_user: AppUser = Depends(require_roles(UserRole.SUPER_ADMIN)),
):
    """The rows IN EFFECT now, one per module (same shape as before, plus
    effective_from/state). Full history: /threshold-config/history."""
    now = datetime.now(timezone.utc)
    current = _in_effect(db, now)
    ids = {r.threshold_config_id for r in current.values()}
    return [_threshold_out(r, now, ids) for r in sorted(current.values(), key=lambda r: r.module.value)]


@router.get("/threshold-config/history")
def threshold_history(
    module: ThresholdModule | None = None,
    page: Page = Depends(page_params),
    db: Session = Depends(get_db),
    current_user: AppUser = Depends(require_roles(UserRole.SUPER_ADMIN)),
):
    """Every threshold row ever created (spec 3.3), newest effective first,
    each labelled in_effect / scheduled / superseded / cancelled."""
    now = datetime.now(timezone.utc)
    ids = {r.threshold_config_id for r in _in_effect(db, now).values()}
    q = db.query(ThresholdConfig)
    if module is not None:
        q = q.filter(ThresholdConfig.module == module)
    rows = page.apply(q.order_by(ThresholdConfig.effective_from.desc(),
                                 ThresholdConfig.threshold_config_id.desc())).all()
    return [_threshold_out(r, now, ids) for r in rows]


@router.post("/threshold-config/{threshold_config_id}/cancel")
def cancel_scheduled_threshold(
    threshold_config_id: int,
    reason: str = Depends(required_reason_body),
    db: Session = Depends(get_db),
    current_user: AppUser = Depends(require_roles(UserRole.SUPER_ADMIN)),
):
    """Only a SCHEDULED (future) row can be cancelled; a row that has
    already been in effect is history and stays."""
    r = db.get(ThresholdConfig, threshold_config_id)
    if r is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Threshold config not found")
    if not r.is_active or _aware(r.effective_from) <= datetime.now(timezone.utc):
        raise HTTPException(status.HTTP_409_CONFLICT, "Only a scheduled (future) threshold can be cancelled")
    r.is_active = False
    write_audit_log(db, current_user.user_id, "threshold_config_cancel", target_table="threshold_config",
                    target_id=r.threshold_config_id, reason=reason)
    db.commit()
    return {"threshold_config_id": r.threshold_config_id, "is_active": False}


ALLOWED_STREAM_SCHEMES = ("rtsp", "rtsps", "http", "https")
# edge heartbeat older than this -> the camera is reported "stale"
HEARTBEAT_STALE_SECONDS = 60


def validate_stream_url(url: str) -> str:
    """Spec 2.3: a stream URL must be rtsp(s):// or http(s):// with a host."""
    url = url.strip()
    try:
        parts = urlsplit(url)
        _ = parts.port  # raises ValueError on a malformed port
    except ValueError:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "stream_url is not a valid URL")
    if parts.scheme.lower() not in ALLOWED_STREAM_SCHEMES or not parts.hostname:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            "stream_url must be rtsp://, rtsps://, http:// or https:// with a host")
    if any(c.isspace() for c in url):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "stream_url must not contain spaces")
    return url


def mask_stream_url(url: str | None) -> str | None:
    """Never return credentials embedded in a stream URL (spec 2.3):
    rtsp://admin:secret@10.0.0.5/live -> rtsp://***:***@10.0.0.5/live"""
    if not url:
        return url
    try:
        parts = urlsplit(url)
        if parts.username is None and parts.password is None:
            return url
        host = parts.hostname or ""
        if ":" in host:  # IPv6 literal
            host = f"[{host}]"
        if parts.port:
            host = f"{host}:{parts.port}"
        return urlunsplit((parts.scheme, f"***:***@{host}", parts.path, parts.query, parts.fragment))
    except ValueError:
        return "***"


def connection_status(cam: Camera, now: datetime | None = None) -> str:
    if cam.last_heartbeat_at is None:
        return "unknown"
    now = now or datetime.now(timezone.utc)
    hb = cam.last_heartbeat_at if cam.last_heartbeat_at.tzinfo else cam.last_heartbeat_at.replace(tzinfo=timezone.utc)
    return "online" if (now - hb).total_seconds() <= HEARTBEAT_STALE_SECONDS else "stale"


def camera_out(c: Camera) -> dict:
    return {
        "camera_id": c.camera_id,
        "zone_id": c.zone_id,
        "latitude": float(c.latitude),
        "longitude": float(c.longitude),
        "stream_url": mask_stream_url(c.stream_url),
        "location_sensitivity": c.location_sensitivity.value if c.location_sensitivity else None,
        "ring_buffer_seconds": c.ring_buffer_seconds,
        "is_active": c.is_active,
        "connection_status": connection_status(c),
        "last_heartbeat_at": c.last_heartbeat_at.isoformat() if c.last_heartbeat_at else None,
        "last_frame_at": c.last_frame_at.isoformat() if c.last_frame_at else None,
    }


class CameraCreate(BaseModel):
    zone_id: int
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    stream_url: str = Field(min_length=1, max_length=500)
    location_sensitivity: LocationSensitivity = LocationSensitivity.NORMAL
    ring_buffer_seconds: int = Field(30, ge=5, le=600)


class CameraUpdate(BaseModel):
    zone_id: int | None = None
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    stream_url: str | None = Field(default=None, min_length=1, max_length=500)
    location_sensitivity: LocationSensitivity | None = None
    ring_buffer_seconds: int | None = Field(default=None, ge=5, le=600)


def _active_zone(db: Session, zone_id: int) -> Zone:
    zone = db.get(Zone, zone_id)
    if zone is None or not zone.is_active:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Zone not found or inactive")
    return zone


@router.get("/")
def list_cameras(
    zone_id: int | None = None,
    is_active: bool | None = None,
    page: Page = Depends(page_params),
    db: Session = Depends(get_db),
    current_user: AppUser = Depends(require_roles(UserRole.SUPER_ADMIN)),
):
    q = db.query(Camera)
    if zone_id is not None:
        q = q.filter(Camera.zone_id == zone_id)
    if is_active is not None:
        q = q.filter(Camera.is_active.is_(is_active))
    return [camera_out(c) for c in page.apply(q.order_by(Camera.camera_id)).all()]


@router.post("/", status_code=status.HTTP_201_CREATED)
def create_camera(
    body: CameraCreate,
    db: Session = Depends(get_db),
    current_user: AppUser = Depends(require_roles(UserRole.SUPER_ADMIN)),
):
    """Register a camera (system administration -> super_admin only).
    stream_url is the camera's own source (e.g. an IP Webcam phone at
    http://<phone-ip>:8080/video); it never leaves the local network."""
    _active_zone(db, body.zone_id)
    data = body.model_dump()
    data["stream_url"] = validate_stream_url(body.stream_url)
    cam = Camera(**data)
    db.add(cam)
    db.flush()
    write_audit_log(db, current_user.user_id, "camera_create", target_table="camera", target_id=cam.camera_id,
                    decision_context={"zone_id": body.zone_id})
    db.commit()
    return {"camera_id": cam.camera_id}


def _get_camera(db: Session, camera_id: int) -> Camera:
    cam = db.get(Camera, camera_id)
    if cam is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Camera not found")
    return cam


@router.get("/{camera_id}")
def get_camera(
    camera_id: int,
    db: Session = Depends(get_db),
    current_user: AppUser = Depends(require_roles(UserRole.SUPER_ADMIN)),
):
    return camera_out(_get_camera(db, camera_id))


@router.patch("/{camera_id}")
def update_camera(
    camera_id: int,
    body: CameraUpdate,
    db: Session = Depends(get_db),
    current_user: AppUser = Depends(require_roles(UserRole.SUPER_ADMIN)),
):
    cam = _get_camera(db, camera_id)
    changes: dict = {}
    updates = body.model_dump(exclude_unset=True, exclude_none=True)
    if "zone_id" in updates:
        _active_zone(db, updates["zone_id"])
    if "stream_url" in updates:
        updates["stream_url"] = validate_stream_url(updates["stream_url"])
    for field, new in updates.items():
        old = getattr(cam, field)
        old_v = old.value if hasattr(old, "value") else (float(old) if field in ("latitude", "longitude") else old)
        new_v = new.value if hasattr(new, "value") else new
        if old_v != new_v:
            # the URL may hold credentials: the audit records THAT it changed,
            # never the value
            changes[field] = "changed" if field == "stream_url" else {"from": old_v, "to": new_v}
            setattr(cam, field, new)
    if changes:
        write_audit_log(db, current_user.user_id, "camera_update", target_table="camera",
                        target_id=cam.camera_id, decision_context=changes)
    db.commit()
    return camera_out(cam)


@router.post("/{camera_id}/deactivate")
def deactivate_camera(
    camera_id: int,
    reason: str = Depends(required_reason_body),
    db: Session = Depends(get_db),
    current_user: AppUser = Depends(require_roles(UserRole.SUPER_ADMIN)),
):
    cam = _get_camera(db, camera_id)
    if not cam.is_active:
        raise HTTPException(status.HTTP_409_CONFLICT, "Camera is already inactive")
    cam.is_active = False
    write_audit_log(db, current_user.user_id, "camera_deactivate", target_table="camera",
                    target_id=cam.camera_id, reason=reason)
    db.commit()
    return camera_out(cam)


@router.post("/{camera_id}/reactivate")
def reactivate_camera(
    camera_id: int,
    reason: str = Depends(required_reason_body),
    db: Session = Depends(get_db),
    current_user: AppUser = Depends(require_roles(UserRole.SUPER_ADMIN)),
):
    cam = _get_camera(db, camera_id)
    if cam.is_active:
        raise HTTPException(status.HTTP_409_CONFLICT, "Camera is already active")
    _active_zone(db, cam.zone_id)
    cam.is_active = True
    write_audit_log(db, current_user.user_id, "camera_reactivate", target_table="camera",
                    target_id=cam.camera_id, reason=reason)
    db.commit()
    return camera_out(cam)


# ------------------------------ edge heartbeat ------------------------------

edge_router = APIRouter(prefix="/edge", tags=["edge"])


class CameraBeat(BaseModel):
    camera_id: int
    last_frame_at: datetime | None = None


class HeartbeatBody(BaseModel):
    edge_node_id: str = Field(default="edge-1", min_length=1, max_length=100)
    cameras: list[CameraBeat] = Field(default_factory=list, max_length=200)


@edge_router.post("/heartbeat", dependencies=[Depends(require_edge_key)])
def edge_heartbeat(body: HeartbeatBody, db: Session = Depends(get_db)):
    """The edge node reports it is alive and when each camera last delivered
    a frame. Not audited (it arrives every few seconds); the state is kept
    on the camera rows and surfaced by GET /cameras and GET /health."""
    now = datetime.now(timezone.utc)
    updated, unknown = [], []
    for beat in body.cameras:
        cam = db.get(Camera, beat.camera_id)
        if cam is None:
            unknown.append(beat.camera_id)
            continue
        cam.last_heartbeat_at = now
        if beat.last_frame_at is not None:
            cam.last_frame_at = beat.last_frame_at
        updated.append(beat.camera_id)
    db.commit()
    return {"received_at": now.isoformat(), "updated": updated, "unknown_cameras": unknown}


class ThresholdConfigCreate(BaseModel):
    module: ThresholdModule
    auto_pass_threshold: float = Field(ge=0.0, le=1.0)
    gray_zone_low: float = Field(ge=0.0, le=1.0)
    # omitted = effective now; a future time schedules it (spec 3.3)
    effective_from: datetime | None = None


@router.post("/threshold-config", status_code=status.HTTP_201_CREATED)
def create_threshold_config(
    body: ThresholdConfigCreate,
    db: Session = Depends(get_db),
    current_user: AppUser = Depends(require_roles(UserRole.SUPER_ADMIN)),
):
    """AD-2.7: independently versioned per module. A new row never edits or
    deactivates an old one: the row in effect is always the latest
    effective_from that is not in the future (spec 3.3), so the history is
    complete and a future value can be scheduled in advance."""
    if body.gray_zone_low > body.auto_pass_threshold:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            "gray_zone_low must not be above auto_pass_threshold")
    now = datetime.now(timezone.utc)
    effective = _aware(body.effective_from) or now
    if effective < now - timedelta(minutes=1):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            "effective_from cannot be in the past (history is not rewritten)")

    row = ThresholdConfig(
        module=body.module,
        auto_pass_threshold=body.auto_pass_threshold,
        gray_zone_low=body.gray_zone_low,
        created_by=current_user.user_id,
        effective_from=effective,
    )
    db.add(row)
    db.flush()
    # threshold changes alter every later automatic decision -> audited (AD-1.6)
    write_audit_log(db, current_user.user_id, "threshold_config_change", target_table="threshold_config",
                    target_id=row.threshold_config_id,
                    decision_context={"module": body.module.value, "auto_pass_threshold": body.auto_pass_threshold,
                                      "gray_zone_low": body.gray_zone_low,
                                      "effective_from": effective.isoformat(),
                                      "scheduled": effective > now})
    db.commit()
    db.refresh(row)
    return {"threshold_config_id": row.threshold_config_id}
