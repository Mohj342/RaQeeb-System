"""Plate reads - the server end of the live pipeline.

POST /plate-reads/ingest  (edge node only, X-Edge-Key)
    One call per TRACKED plate (the edge has already voted across frames).
    In one transaction: DETECTION -> PLATE_READ (decision frozen with the
    threshold in effect, AD-2.6) -> composite-key blacklist match (AD-2.1)
    -> review panel when uncertain (AD-3.5) -> audit -> real-time push.
    Idempotent on frame_ref, so the edge's offline queue (AD-8.1) can
    safely resend after a dropped connection.

GET /plate-reads/recent  (all roles, traffic officer zone-scoped - AD-1.2)
"""
import hmac
from datetime import datetime

from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.audit import required_reason_query, write_audit_log
from app.core.config import settings
from app.core.database import get_db
from app.core.pagination import Page, page_params
from app.core.rbac import ALL_ROLES, require_roles
from app.core.realtime import hub
from app.domains.plate_reads import logic
from app.domains.plate_reads.service import (
    FEED_ROLES, active_plate_threshold, create_review_panel, ensure_governorate,
    get_or_create_model_version, match_blacklist, push_match_alerts,
)
from app.models.cameras import Camera
from app.models.detections import Detection
from app.models.enums import DecisionPath, ModelType, ReadStatus, SyncStatus, UserRole
from app.models.organization import AppUser
from app.models.plate_reads import PlateRead

router = APIRouter(prefix="/plate-reads", tags=["plate_reads"])


# moved to app.core.edge_auth (shared by every edge endpoint); re-exported
# here so existing imports keep working
from app.core.edge_auth import require_edge_key  # noqa: E402,F401


class HeadReading(BaseModel):
    text: str = ""
    confidence: float = Field(0.0, ge=0.0, le=1.0)
    char_steps: list[int] = []      # CTC time step of each emitted digit (split evidence)
    vote_share: float | None = None  # share of tracked frames that produced this text


class ModelTags(BaseModel):
    yolo: str
    crnn_western: str
    crnn_arabic: str


class IngestBody(BaseModel):
    camera_id: int
    captured_at: datetime
    frame_ref: str = Field(min_length=1, max_length=500)  # local path only (AD-8.2)
    crop_ref: str | None = None
    bbox: dict | None = None
    yolo_confidence: float = Field(ge=0.0, le=1.0)
    models: ModelTags
    western: HeadReading
    arabic: HeadReading
    frames_voted: int = 1


def _summary(read: PlateRead, panel_id: int | None, duplicate: bool = False) -> dict:
    return {
        "plate_read_id": read.plate_read_id,
        "detection_id": read.detection_id,
        "duplicate": duplicate,
        "read_status": read.read_status.value,
        "cross_verify_result": read.cross_verify_result.value if read.cross_verify_result else None,
        "decision_path": read.decision_path.value if read.decision_path else None,
        "governorate_code": read.governorate_code,
        "plate_number": read.plate_number,
        "final_confidence": float(read.final_confidence) if read.final_confidence is not None else None,
        "threshold_value_snapshot": float(read.threshold_value_snapshot) if read.threshold_value_snapshot is not None else None,
        "panel_id": panel_id,
        "matches": [{"match_id": m.match_id, "blacklist_id": m.blacklist_id, "match_type": m.match_type.value}
                    for m in read.blacklist_matches],
    }


@router.post("/ingest", dependencies=[Depends(require_edge_key)])
def ingest(body: IngestBody, db: Session = Depends(get_db)):
    camera = db.get(Camera, body.camera_id)
    if camera is None or not camera.is_active:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Camera {body.camera_id} not found or inactive")

    existing = db.query(Detection).filter(Detection.frame_ref == body.frame_ref).one_or_none()
    if existing is not None and existing.plate_read is not None:
        pr = existing.plate_read
        return _summary(pr, pr.review_panel.panel_id if pr.review_panel else None, duplicate=True)

    yolo_v = get_or_create_model_version(db, ModelType.YOLO_V8N, body.models.yolo)
    w_v = get_or_create_model_version(db, ModelType.CRNN_WESTERN, body.models.crnn_western)
    get_or_create_model_version(db, ModelType.CRNN_ARABIC, body.models.crnn_arabic)

    det = Detection(
        camera_id=camera.camera_id,
        yolo_model_version_id=yolo_v.model_version_id,
        captured_at=body.captured_at,
        frame_ref=body.frame_ref,
        bbox=body.bbox,
        yolo_confidence=round(body.yolo_confidence, 4),
        sync_status=SyncStatus.SYNCED,  # it reached the server
    )
    db.add(det)
    db.flush()

    th_id, auto_pass, gray_low = active_plate_threshold(db)
    d = logic.decide(body.western.text, body.western.confidence, body.arabic.text, body.arabic.confidence,
                     auto_pass, gray_low)
    if d.governorate_code is not None:
        ensure_governorate(db, d.governorate_code)

    read = PlateRead(
        detection_id=det.detection_id,
        crnn_model_version_id=w_v.model_version_id,
        western_head_read=body.western.text[:10] or None,
        western_head_confidence=round(body.western.confidence, 4),
        arabic_head_read=body.arabic.text[:10] or None,
        arabic_head_confidence=round(body.arabic.confidence, 4),
        cross_verify_result=d.cross_verify_result,
        plate_number=d.plate_number,
        governorate_code=d.governorate_code,
        final_confidence=round(d.final_confidence, 4),
        threshold_config_id=th_id,
        threshold_value_snapshot=round(auto_pass, 4),
        decision_path=d.decision_path,
        paddlex_consulted=False,
        read_status=d.read_status,
    )
    db.add(read)
    db.flush()

    matches = match_blacklist(db, read, d.candidates, confirmed=d.decision_path == DecisionPath.AUTO_PASS)
    panel = create_review_panel(db, read, camera.zone_id) if d.needs_panel else None

    write_audit_log(
        db, None, "plate_read_ingest", target_table="plate_read", target_id=read.plate_read_id,
        decision_context={
            "camera_id": camera.camera_id, "reason": d.reason,
            "threshold": {"config_id": th_id, "auto_pass": auto_pass, "gray_low": gray_low},
            "frames_voted": body.frames_voted,
            "western": body.western.model_dump(), "arabic": body.arabic.model_dump(),
            "candidates": [{"gov": c.governorate_code, "plate": c.plate_number} for c in d.candidates],
            "crop_ref": body.crop_ref, "models": body.models.model_dump(),
        },
    )
    db.commit()
    db.refresh(read)

    # push AFTER commit so a dashboard never sees a row that rolled back
    push_match_alerts(db, matches, camera.camera_id, camera.zone_id)
    hub.publish({
        "type": "plate_read",
        **_summary(read, panel.panel_id if panel else None),
        "camera_id": camera.camera_id,
        "captured_at": body.captured_at.isoformat(),
        "western_read": body.western.text, "arabic_read": body.arabic.text,
        "reason": d.reason,
    }, FEED_ROLES, camera.zone_id)
    db.commit()
    db.refresh(read)
    return _summary(read, panel.panel_id if panel else None)


@router.get("/recent")
def recent(
    page: Page = Depends(page_params),
    db: Session = Depends(get_db),
    current_user: AppUser = Depends(require_roles(*ALL_ROLES)),
):
    q = db.query(PlateRead).join(Detection, PlateRead.detection_id == Detection.detection_id)
    q = _scope_to_user(db, q, current_user)
    rows = page.apply(q.order_by(PlateRead.plate_read_id.desc())).all()
    return [_read_row(r) for r in rows]


# ------------------------- spec 3.1: query the reads -------------------------

def _scope_to_user(db: Session, q, current_user: AppUser):
    """AD-1.2: a traffic officer sees only their own zone. An officer with
    NO zone sees nothing (previously: everything - fixed 05-11-2026)."""
    if current_user.role == UserRole.TRAFFIC_OFFICER:
        if current_user.zone_id is None:
            return q.filter(False)
        cam_ids = [c.camera_id for c in db.query(Camera.camera_id).filter(Camera.zone_id == current_user.zone_id)]
        q = q.filter(Detection.camera_id.in_(cam_ids))
    return q


def _read_row(r: PlateRead) -> dict:
    s = _summary(r, r.review_panel.panel_id if r.review_panel else None)
    s.update({
        "camera_id": r.detection.camera_id,
        "captured_at": r.detection.captured_at.isoformat() if r.detection.captured_at else None,
        "western_read": r.western_head_read, "arabic_read": r.arabic_head_read,
    })
    return s


@router.get("/")
def list_plate_reads(
    camera_id: int | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
    read_status: ReadStatus | None = None,
    decision_path: DecisionPath | None = None,
    page: Page = Depends(page_params),
    db: Session = Depends(get_db),
    current_user: AppUser = Depends(require_roles(*ALL_ROLES)),
):
    q = db.query(PlateRead).join(Detection, PlateRead.detection_id == Detection.detection_id)
    q = _scope_to_user(db, q, current_user)
    if camera_id is not None:
        q = q.filter(Detection.camera_id == camera_id)
    if since is not None:
        q = q.filter(Detection.captured_at >= since)
    if until is not None:
        q = q.filter(Detection.captured_at < until)
    if read_status is not None:
        q = q.filter(PlateRead.read_status == read_status)
    if decision_path is not None:
        q = q.filter(PlateRead.decision_path == decision_path)
    rows = page.apply(q.order_by(PlateRead.plate_read_id.desc())).all()
    return [_read_row(r) for r in rows]


SEARCH_ROLES = (UserRole.SECURITY_OFFICER, UserRole.SUPER_ADMIN)


@router.get("/search")
def search_by_plate(
    plate_number: str = Query(..., pattern=r"^[0-9]{1,6}$"),
    governorate_code: int | None = Query(None, ge=1, le=22),
    reason: str = Depends(required_reason_query),
    case_number: str | None = Query(None, max_length=100),
    page: Page = Depends(page_params),
    db: Session = Depends(get_db),
    current_user: AppUser = Depends(require_roles(*SEARCH_ROLES)),
):
    """Vehicle tracking by plate (spec 3.1). The most abusable query in the
    system - following a specific car - so: security_officer and
    super_admin only (the 'View live tracking' row of rbac_matrix), a
    mandatory reason, an optional case number, and every search audited
    with exactly what was searched and how many results came back."""
    q = (db.query(PlateRead).join(Detection, PlateRead.detection_id == Detection.detection_id)
         .filter(PlateRead.plate_number == plate_number))
    if governorate_code is not None:
        q = q.filter(PlateRead.governorate_code == governorate_code)
    rows = page.apply(q.order_by(Detection.captured_at.desc(), PlateRead.plate_read_id.desc())).all()
    write_audit_log(db, current_user.user_id, "plate_search", target_table="plate_read",
                    decision_context={"plate_number": plate_number, "governorate_code": governorate_code,
                                      "case_number": case_number, "results": len(rows),
                                      "offset": page.offset},
                    reason=reason)
    db.commit()
    return [_read_row(r) for r in rows]


def _get_visible_read(db: Session, plate_read_id: int, current_user: AppUser) -> PlateRead:
    q = (db.query(PlateRead).join(Detection, PlateRead.detection_id == Detection.detection_id)
         .filter(PlateRead.plate_read_id == plate_read_id))
    read = _scope_to_user(db, q, current_user).one_or_none()
    if read is None:  # outside the caller's zone looks exactly like "not found"
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Plate read not found")
    return read


@router.get("/{plate_read_id}")
def get_plate_read(
    plate_read_id: int,
    db: Session = Depends(get_db),
    current_user: AppUser = Depends(require_roles(*ALL_ROLES)),
):
    r = _get_visible_read(db, plate_read_id, current_user)
    out = _read_row(r)
    out.update({
        "western_head_confidence": float(r.western_head_confidence) if r.western_head_confidence is not None else None,
        "arabic_head_confidence": float(r.arabic_head_confidence) if r.arabic_head_confidence is not None else None,
        "yolo_confidence": float(r.detection.yolo_confidence) if r.detection.yolo_confidence is not None else None,
        "bbox": r.detection.bbox,
        "threshold_config_id": r.threshold_config_id,
        "panels": [{"panel_id": p.panel_id, "level": p.level, "tier": p.permission_tier.value,
                    "status": p.status.value} for p in r.review_panels],
        # evidence stays on local disk (AD-8.2); the browser fetches it
        # through the server, with the same permission check as this read
        "evidence": {
            "frame_url": f"{settings.api_v1_prefix}/plate-reads/{r.plate_read_id}/evidence?kind=frame",
            "crop_url": f"{settings.api_v1_prefix}/plate-reads/{r.plate_read_id}/evidence?kind=crop",
        },
    })
    return out


@router.get("/{plate_read_id}/evidence")
def plate_read_evidence(
    plate_read_id: int,
    kind: Literal["frame", "crop"] = "frame",
    db: Session = Depends(get_db),
    current_user: AppUser = Depends(require_roles(*ALL_ROLES)),
):
    r = _get_visible_read(db, plate_read_id, current_user)
    ref = r.detection.frame_ref
    if kind == "crop":
        ref = ref.replace("_frame.jpg", "_crop.jpg")
    root = settings.evidence_root.resolve()
    path = (root / ref).resolve()
    # the stored path must stay inside the evidence root: "..", absolute
    # paths and symlinks pointing outside are refused
    if root not in path.parents or not path.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Evidence image not found on this server")
    write_audit_log(db, current_user.user_id, "plate_read_evidence_view", target_table="plate_read",
                    target_id=r.plate_read_id, decision_context={"kind": kind})
    db.commit()
    return FileResponse(path, media_type="image/jpeg")
