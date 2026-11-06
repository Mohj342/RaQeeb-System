"""Zones (spec 2.2) and governorates (spec 2.4).

Zones - rbac_matrix "system administration" -> super_admin manages them.
  GET    /zones                    super_admin, manager (read)
  POST   /zones                    super_admin
  PATCH  /zones/{id}               super_admin (name / region)
  POST   /zones/{id}/deactivate    super_admin, mandatory reason. Refused
                                   (409) while the zone still has active
                                   cameras or active users: move them first.
  POST   /zones/{id}/reactivate    super_admin, mandatory reason.
Zones are never deleted.

Governorates - the 22 codes are fixed (AD-2.2). Their Arabic names are NOT
invented here: an unnamed code is shown as "رمز المحافظة N" until the super
admin enters the real name (spec 2.4).
  GET    /governorates             any authenticated role
  PATCH  /governorates/{code}      super_admin, audited (old and new name)
"""
from fastapi import APIRouter, Depends, HTTPException, Path, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.audit import required_reason_body, write_audit_log
from app.core.database import get_db
from app.core.pagination import Page, page_params
from app.core.rbac import ALL_ROLES, require_roles
from app.models.cameras import Camera
from app.models.enums import UserRole
from app.models.organization import AppUser, Governorate, Zone

router = APIRouter(tags=["zones"])

GOVERNORATE_CODES = range(1, 23)


def placeholder_name(code: int) -> str:
    return f"رمز المحافظة {code}"


def _zone_out(z: Zone) -> dict:
    return {"zone_id": z.zone_id, "name_ar": z.name_ar, "region": z.region, "is_active": z.is_active}


@router.get("/zones")
def list_zones(
    is_active: bool | None = None,
    page: Page = Depends(page_params),
    db: Session = Depends(get_db),
    current_user: AppUser = Depends(require_roles(UserRole.SUPER_ADMIN, UserRole.MANAGER)),
):
    q = db.query(Zone)
    if is_active is not None:
        q = q.filter(Zone.is_active.is_(is_active))
    return [_zone_out(z) for z in page.apply(q.order_by(Zone.zone_id)).all()]


class ZoneCreate(BaseModel):
    name_ar: str = Field(min_length=2, max_length=150)
    region: str = Field(min_length=2, max_length=150)


class ZoneUpdate(BaseModel):
    name_ar: str | None = Field(default=None, min_length=2, max_length=150)
    region: str | None = Field(default=None, min_length=2, max_length=150)


@router.post("/zones", status_code=status.HTTP_201_CREATED)
def create_zone(
    body: ZoneCreate,
    db: Session = Depends(get_db),
    current_user: AppUser = Depends(require_roles(UserRole.SUPER_ADMIN)),
):
    z = Zone(name_ar=body.name_ar.strip(), region=body.region.strip())
    db.add(z)
    db.flush()
    write_audit_log(db, current_user.user_id, "zone_create", target_table="zone", target_id=z.zone_id,
                    decision_context={"name_ar": z.name_ar, "region": z.region})
    db.commit()
    return _zone_out(z)


def _get_zone(db: Session, zone_id: int) -> Zone:
    z = db.get(Zone, zone_id)
    if z is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Zone not found")
    return z


@router.patch("/zones/{zone_id}")
def update_zone(
    zone_id: int,
    body: ZoneUpdate,
    db: Session = Depends(get_db),
    current_user: AppUser = Depends(require_roles(UserRole.SUPER_ADMIN)),
):
    z = _get_zone(db, zone_id)
    changes = {}
    for field in ("name_ar", "region"):
        new = getattr(body, field)
        if new is not None and new.strip() != getattr(z, field):
            changes[field] = {"from": getattr(z, field), "to": new.strip()}
            setattr(z, field, new.strip())
    if changes:
        write_audit_log(db, current_user.user_id, "zone_update", target_table="zone", target_id=z.zone_id,
                        decision_context=changes)
    db.commit()
    return _zone_out(z)


@router.post("/zones/{zone_id}/deactivate")
def deactivate_zone(
    zone_id: int,
    reason: str = Depends(required_reason_body),
    db: Session = Depends(get_db),
    current_user: AppUser = Depends(require_roles(UserRole.SUPER_ADMIN)),
):
    z = _get_zone(db, zone_id)
    if not z.is_active:
        raise HTTPException(status.HTTP_409_CONFLICT, "Zone is already inactive")
    cams = db.query(Camera).filter(Camera.zone_id == zone_id, Camera.is_active.is_(True)).count()
    users = db.query(AppUser).filter(AppUser.zone_id == zone_id, AppUser.is_active.is_(True)).count()
    if cams or users:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"Zone still has {cams} active camera(s) and {users} active user(s); "
                            "move or deactivate them first")
    z.is_active = False
    write_audit_log(db, current_user.user_id, "zone_deactivate", target_table="zone", target_id=z.zone_id,
                    reason=reason)
    db.commit()
    return _zone_out(z)


@router.post("/zones/{zone_id}/reactivate")
def reactivate_zone(
    zone_id: int,
    reason: str = Depends(required_reason_body),
    db: Session = Depends(get_db),
    current_user: AppUser = Depends(require_roles(UserRole.SUPER_ADMIN)),
):
    z = _get_zone(db, zone_id)
    if z.is_active:
        raise HTTPException(status.HTTP_409_CONFLICT, "Zone is already active")
    z.is_active = True
    write_audit_log(db, current_user.user_id, "zone_reactivate", target_table="zone", target_id=z.zone_id,
                    reason=reason)
    db.commit()
    return _zone_out(z)


# --------------------------- governorates ---------------------------

@router.get("/governorates")
def list_governorates(
    db: Session = Depends(get_db),
    current_user: AppUser = Depends(require_roles(*ALL_ROLES)),
):
    """All 22 codes, always. A code without a stored name is returned with
    the placeholder and named=false - nothing is written by a read."""
    stored = {g.governorate_code: g.name_ar for g in db.query(Governorate)}
    out = []
    for code in GOVERNORATE_CODES:
        name = stored.get(code)
        named = name is not None and name != placeholder_name(code)
        out.append({"governorate_code": code, "name_ar": name or placeholder_name(code), "named": named})
    return out


class GovernorateUpdate(BaseModel):
    name_ar: str = Field(min_length=2, max_length=150)


@router.patch("/governorates/{code}")
def rename_governorate(
    body: GovernorateUpdate,
    code: int = Path(ge=1, le=22),
    db: Session = Depends(get_db),
    current_user: AppUser = Depends(require_roles(UserRole.SUPER_ADMIN)),
):
    g = db.get(Governorate, code)
    new_name = " ".join(body.name_ar.split())
    old_name = g.name_ar if g is not None else None
    if g is None:
        g = Governorate(governorate_code=code, name_ar=new_name)
        db.add(g)
    else:
        g.name_ar = new_name
    write_audit_log(db, current_user.user_id, "governorate_rename", target_table="governorate", target_id=code,
                    decision_context={"from": old_name, "to": new_name})
    db.commit()
    return {"governorate_code": code, "name_ar": new_name, "named": True}
