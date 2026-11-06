"""Emergency response - sequential escalation + notification adapters.

rbac_matrix.md row implemented here:
  - Add / manage responder entities (data-only operation): super_admin ONLY.
    AD-6.1: entity_type is a plain data field - adding a hospital later is
    one row here, never a code change.

The adapter contract/registry under adapters/ predates this endpoint
(AD-7.3 needed to exist before any sending code was written against it).
"""
from fastapi import APIRouter, Depends, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.audit import write_audit_log
from app.core.database import get_db
from app.core.pagination import Page, page_params
from app.core.rbac import require_roles
from app.models.emergency_response import ResponderEntity
from app.models.enums import ChannelType, ResponderEntityType, UserRole
from app.models.organization import AppUser

router = APIRouter(prefix="/emergency-response", tags=["emergency_response"])


class ResponderEntityCreate(BaseModel):
    name: str
    entity_type: ResponderEntityType
    latitude: float
    longitude: float
    channel_type: ChannelType
    channel_config: dict | None = None


@router.post("/entities", status_code=status.HTTP_201_CREATED)
def create_responder_entity(
    body: ResponderEntityCreate,
    db: Session = Depends(get_db),
    current_user: AppUser = Depends(require_roles(UserRole.SUPER_ADMIN)),
):
    entity = ResponderEntity(
        name=body.name,
        entity_type=body.entity_type,
        latitude=body.latitude,
        longitude=body.longitude,
        channel_type=body.channel_type,
        channel_config=body.channel_config,
        created_by=current_user.user_id,
    )
    db.add(entity)
    write_audit_log(
        db, current_user.user_id, "responder_entity_create", target_table="responder_entity",
        decision_context={"entity_type": body.entity_type.value, "name": body.name},
    )
    db.commit()
    db.refresh(entity)
    return {"entity_id": entity.entity_id}


@router.get("/entities")
def list_responder_entities(
    page: Page = Depends(page_params),
    db: Session = Depends(get_db),
    current_user: AppUser = Depends(require_roles(UserRole.SUPER_ADMIN)),
):
    rows = page.apply(db.query(ResponderEntity).order_by(ResponderEntity.entity_id)).all()
    return [
        {"entity_id": r.entity_id, "name": r.name, "entity_type": r.entity_type.value, "channel_type": r.channel_type.value}
        for r in rows
    ]
