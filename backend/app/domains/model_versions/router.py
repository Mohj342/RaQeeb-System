"""Model versions (AD-8.4, spec 3.3) - super_admin only.

Every detection / read / incident references the exact model version that
produced it. Versions are registered automatically by the edge ingest
(get_or_create_model_version, tag = run folder + first 8 hex of SHA-256);
here they are listed, inspected, given their evaluation metrics, and
activated / deactivated. Every change is audited with a mandatory reason.
Deactivating a version is a record of a decision; it does not stop an edge
node that still runs that file (the edge chooses its weights locally).
"""
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.audit import REASON_MAX_LENGTH, REASON_MIN_LENGTH, write_audit_log
from app.core.database import get_db
from app.core.pagination import Page, page_params
from app.core.rbac import require_roles
from app.models.cameras import ModelVersion
from app.models.detections import Detection
from app.models.enums import ModelType, UserRole
from app.models.organization import AppUser
from app.models.plate_reads import PlateRead

router = APIRouter(prefix="/model-versions", tags=["model_versions"])


def _out(m: ModelVersion) -> dict:
    return {
        "model_version_id": m.model_version_id,
        "model_type": m.model_type.value,
        "version_tag": m.version_tag,
        "eval_metrics": m.eval_metrics,
        "deployed_at": m.deployed_at.isoformat() if m.deployed_at else None,
        "is_active": m.is_active,
    }


@router.get("/")
def list_model_versions(
    model_type: ModelType | None = None,
    is_active: bool | None = None,
    page: Page = Depends(page_params),
    db: Session = Depends(get_db),
    current_user: AppUser = Depends(require_roles(UserRole.SUPER_ADMIN)),
):
    q = db.query(ModelVersion)
    if model_type is not None:
        q = q.filter(ModelVersion.model_type == model_type)
    if is_active is not None:
        q = q.filter(ModelVersion.is_active.is_(is_active))
    return [_out(m) for m in page.apply(q.order_by(ModelVersion.model_version_id.desc())).all()]


@router.get("/{model_version_id}")
def get_model_version(
    model_version_id: int,
    db: Session = Depends(get_db),
    current_user: AppUser = Depends(require_roles(UserRole.SUPER_ADMIN)),
):
    m = db.get(ModelVersion, model_version_id)
    if m is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Model version not found")
    out = _out(m)
    # how much of the data this version produced (traceability, AD-8.4)
    out["usage"] = {
        "detections": db.query(func.count(Detection.detection_id))
        .filter(Detection.yolo_model_version_id == m.model_version_id).scalar(),
        "plate_reads": db.query(func.count(PlateRead.plate_read_id))
        .filter(PlateRead.crnn_model_version_id == m.model_version_id).scalar(),
    }
    return out


class ModelVersionUpdate(BaseModel):
    is_active: bool | None = None
    # e.g. {"exact_match": 0.5695, "char_similarity": 0.784, "eval_set": "val_151", "n": 151}
    eval_metrics: dict | None = None
    reason: str = Field(min_length=REASON_MIN_LENGTH, max_length=REASON_MAX_LENGTH)


@router.patch("/{model_version_id}")
def update_model_version(
    model_version_id: int,
    body: ModelVersionUpdate,
    db: Session = Depends(get_db),
    current_user: AppUser = Depends(require_roles(UserRole.SUPER_ADMIN)),
):
    m = db.get(ModelVersion, model_version_id)
    if m is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Model version not found")
    reason = " ".join(body.reason.split())
    if len(reason) < REASON_MIN_LENGTH:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            f"A reason of at least {REASON_MIN_LENGTH} characters is required")
    changes: dict = {}
    if body.is_active is not None and body.is_active != m.is_active:
        changes["is_active"] = {"from": m.is_active, "to": body.is_active}
        m.is_active = body.is_active
    if body.eval_metrics is not None:
        if len(str(body.eval_metrics)) > 10_000:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "eval_metrics is too large")
        changes["eval_metrics"] = {"from": m.eval_metrics, "to": body.eval_metrics}
        m.eval_metrics = body.eval_metrics
    if not changes:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Nothing to change")
    write_audit_log(db, current_user.user_id, "model_version_update", target_table="model_version",
                    target_id=m.model_version_id, decision_context=changes, reason=reason)
    db.commit()
    return _out(m)
