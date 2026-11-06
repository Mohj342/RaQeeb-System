"""Blacklist entries, composite-key matching (AD-2.1) and the alert workflow.

rbac_matrix.md rows implemented here:
  - View blacklist: security_officer, manager(read-only), super_admin;
    traffic_officer DENIED (explicit).
  - Add to blacklist: security_officer, super_admin; manager DENIED (1).
    Deactivating / reactivating an entry is a write -> same roles.
  - Receive blacklist-hit alerts (incl. suspected matches): security_officer,
    super_admin; manager DENIED (1), traffic_officer DENIED.
  - CSV import: super_admin only (bulk write, spec 2.5).

Entries are never deleted (NFR-7): PATCH /blacklist/{id} with is_active and
a mandatory reason. Matching only ever considers active entries
(plate_reads/service.match_blacklist), so a deactivation takes effect on the
very next read. The full history of an entry is read from the append-only
audit_log (GET /blacklist/{id}/history) - no second history table that
could drift from it.

Alert workflow (spec 2.6), on blacklist_match:
    new --ack(note)--> acknowledged --resolve(outcome, note)--> resolved
outcome: true_match | false_match | unable_to_verify. The outcome is kept as
data: it is how the false-alarm rate will be measured later.
"""
import csv
import io
import re
from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.audit import REASON_MAX_LENGTH, REASON_MIN_LENGTH, write_audit_log
from app.core.database import get_db
from app.core.pagination import Page, page_params
from app.core.rbac import require_roles
from app.domains.plate_reads.service import ensure_governorate
from app.models.audit import AuditLog
from app.models.blacklist import BlacklistEntry, BlacklistMatch
from app.models.enums import UserRole, VehicleType
from app.models.organization import AppUser

router = APIRouter(prefix="/blacklist", tags=["blacklist"])

VIEW_ROLES = (UserRole.SECURITY_OFFICER, UserRole.MANAGER, UserRole.SUPER_ADMIN)
WRITE_ROLES = (UserRole.SECURITY_OFFICER, UserRole.SUPER_ADMIN)
ALERT_ROLES = (UserRole.SECURITY_OFFICER, UserRole.SUPER_ADMIN)

PLATE_PATTERN = r"^[0-9]{1,6}$"
IMPORT_MAX_ROWS = 5000


def _clean_reason(reason: str | None) -> str:
    cleaned = " ".join((reason or "").split())
    if len(cleaned) < REASON_MIN_LENGTH:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            f"A reason of at least {REASON_MIN_LENGTH} characters is required")
    return cleaned


def _entry_out(r: BlacklistEntry) -> dict:
    return {
        "blacklist_id": r.blacklist_id,
        "governorate_code": r.governorate_code,
        "plate_number": r.plate_number,
        "reason": r.reason,
        "vehicle_type": r.vehicle_type.value if r.vehicle_type else None,
        "is_active": r.is_active,
        "added_by": r.added_by,
        "added_at": r.added_at.isoformat() if r.added_at else None,
        "deactivated_at": r.deactivated_at.isoformat() if r.deactivated_at else None,
    }


@router.get("/")
def list_blacklist(
    governorate_code: int | None = None,
    plate_number: str | None = None,
    reason_contains: str | None = None,
    status_filter: Literal["active", "inactive", "all"] = "active",
    page: Page = Depends(page_params),
    db: Session = Depends(get_db),
    current_user: AppUser = Depends(require_roles(*VIEW_ROLES)),
):
    """List / search (spec 2.5). Defaults to active entries, as before.
    plate_number matches exactly. Every search is audited with its filters."""
    q = db.query(BlacklistEntry)
    if status_filter == "active":
        q = q.filter(BlacklistEntry.is_active.is_(True))
    elif status_filter == "inactive":
        q = q.filter(BlacklistEntry.is_active.is_(False))
    if governorate_code is not None:
        q = q.filter(BlacklistEntry.governorate_code == governorate_code)
    if plate_number:
        q = q.filter(BlacklistEntry.plate_number == plate_number.strip())
    if reason_contains:
        q = q.filter(BlacklistEntry.reason.ilike(f"%{reason_contains.strip()}%"))
    filters = {k: v for k, v in {"governorate_code": governorate_code, "plate_number": plate_number,
                                 "reason_contains": reason_contains, "status": status_filter}.items()
               if v is not None}
    write_audit_log(db, current_user.user_id, "blacklist_view", target_table="blacklist_entry",
                    decision_context={"filters": filters})
    db.commit()
    rows = page.apply(q.order_by(BlacklistEntry.blacklist_id.desc())).all()
    return [_entry_out(r) for r in rows]


class BlacklistCreate(BaseModel):
    # AD-2.2: governorate 1..22, plate number 1-6 digits - validated here so
    # an impossible value is a 422, not a database error
    governorate_code: int = Field(ge=1, le=22)
    plate_number: str = Field(pattern=PLATE_PATTERN)
    reason: str | None = Field(default=None, max_length=500)
    vehicle_type: VehicleType | None = None


def _existing(db: Session, gov: int, plate: str) -> BlacklistEntry | None:
    # the unique index spans ALL rows (active or not), so look at all of them
    return (db.query(BlacklistEntry)
            .filter(BlacklistEntry.governorate_code == gov, BlacklistEntry.plate_number == plate)
            .one_or_none())


@router.post("/", status_code=status.HTTP_201_CREATED)
def add_to_blacklist(
    body: BlacklistCreate,
    db: Session = Depends(get_db),
    current_user: AppUser = Depends(require_roles(*WRITE_ROLES)),
):
    existing = _existing(db, body.governorate_code, body.plate_number)
    if existing is not None and existing.is_active:
        raise HTTPException(status.HTTP_409_CONFLICT, "This governorate+plate combination is already blacklisted")
    if existing is not None:
        # previously a raw unique-index violation (500)
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"This governorate+plate combination exists as inactive entry "
                            f"{existing.blacklist_id}; reactivate it instead")

    # governorate_code is a FK; the lookup row may not be seeded yet
    # (names come from Mohammed later - spec 2.4: placeholder label only)
    ensure_governorate(db, body.governorate_code)
    entry = BlacklistEntry(
        governorate_code=body.governorate_code,
        plate_number=body.plate_number,
        reason=body.reason,
        vehicle_type=body.vehicle_type,
        added_by=current_user.user_id,
    )
    db.add(entry)
    db.flush()
    write_audit_log(
        db, current_user.user_id, "blacklist_add", target_table="blacklist_entry", target_id=entry.blacklist_id,
        decision_context={"governorate_code": body.governorate_code, "plate_number": body.plate_number},
        reason=body.reason,
    )
    db.commit()
    db.refresh(entry)
    return {"blacklist_id": entry.blacklist_id}


class BlacklistStatusChange(BaseModel):
    is_active: bool
    reason: str = Field(min_length=REASON_MIN_LENGTH, max_length=REASON_MAX_LENGTH)


@router.patch("/{blacklist_id}")
def set_blacklist_status(
    blacklist_id: int,
    body: BlacklistStatusChange,
    db: Session = Depends(get_db),
    current_user: AppUser = Depends(require_roles(*WRITE_ROLES)),
):
    """Deactivate (is_active=false) or reactivate (true), always with a
    reason. Never deletes. 409 if the entry is already in that state."""
    entry = db.get(BlacklistEntry, blacklist_id)
    if entry is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Blacklist entry not found")
    if entry.is_active == body.is_active:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"Entry is already {'active' if entry.is_active else 'inactive'}")
    reason = _clean_reason(body.reason)
    entry.is_active = body.is_active
    entry.deactivated_at = None if body.is_active else datetime.now(timezone.utc)
    write_audit_log(db, current_user.user_id,
                    "blacklist_reactivate" if body.is_active else "blacklist_deactivate",
                    target_table="blacklist_entry", target_id=entry.blacklist_id,
                    decision_context={"governorate_code": entry.governorate_code,
                                      "plate_number": entry.plate_number},
                    reason=reason)
    db.commit()
    db.refresh(entry)
    return _entry_out(entry)


@router.get("/{blacklist_id}/history")
def blacklist_history(
    blacklist_id: int,
    db: Session = Depends(get_db),
    current_user: AppUser = Depends(require_roles(*VIEW_ROLES)),
):
    """Every recorded change of one entry, oldest first, from the audit log."""
    entry = db.get(BlacklistEntry, blacklist_id)
    if entry is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Blacklist entry not found")
    rows = (db.query(AuditLog)
            .filter(AuditLog.target_table == "blacklist_entry", AuditLog.target_id == blacklist_id,
                    AuditLog.action_type.in_(("blacklist_add", "blacklist_deactivate",
                                              "blacklist_reactivate", "blacklist_import")))
            .order_by(AuditLog.created_at, AuditLog.audit_id).all())
    write_audit_log(db, current_user.user_id, "blacklist_history_view", target_table="blacklist_entry",
                    target_id=blacklist_id)
    db.commit()
    return {
        "entry": _entry_out(entry),
        "history": [{"action": r.action_type, "by_user_id": r.user_id, "reason": r.reason,
                     "at": r.created_at.isoformat() if r.created_at else None} for r in rows],
    }


# ------------------------------- CSV import -------------------------------

@router.post("/import")
async def import_blacklist(
    file: UploadFile = File(..., description="CSV with header: governorate_code,plate_number[,reason][,vehicle_type]"),
    reason: str = Form(..., min_length=REASON_MIN_LENGTH, max_length=REASON_MAX_LENGTH),
    db: Session = Depends(get_db),
    current_user: AppUser = Depends(require_roles(UserRole.SUPER_ADMIN)),
):
    """Bulk add (spec 2.5). Every line is validated on its own; valid lines
    are added, invalid or duplicate ones are reported with the cause. The
    whole request is ONE audited event with the counts; each added entry
    also gets its own blacklist_import row so its history is complete."""
    import_reason = _clean_reason(reason)
    raw = await file.read()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "File must be UTF-8 encoded CSV")

    reader = csv.DictReader(io.StringIO(text))
    headers = [h.strip() for h in (reader.fieldnames or [])]
    if "governorate_code" not in headers or "plate_number" not in headers:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            "CSV header must include governorate_code and plate_number")

    accepted, rejected = [], []
    seen: set[tuple[int, str]] = set()
    plate_re = re.compile(PLATE_PATTERN)
    for line_no, row in enumerate(reader, start=2):  # line 1 is the header
        if line_no - 1 > IMPORT_MAX_ROWS:
            rejected.append({"line": line_no, "reason": f"file exceeds {IMPORT_MAX_ROWS} rows; rest ignored"})
            break
        row = {(k or "").strip(): (v or "").strip() for k, v in row.items()}
        gov_s, plate = row.get("governorate_code", ""), row.get("plate_number", "")
        if not gov_s.isdigit() or not 1 <= int(gov_s) <= 22:
            rejected.append({"line": line_no, "reason": "governorate_code must be 1-22"})
            continue
        if not plate_re.match(plate):
            rejected.append({"line": line_no, "reason": "plate_number must be 1-6 digits"})
            continue
        vt_s = row.get("vehicle_type", "")
        vehicle_type = None
        if vt_s:
            try:
                vehicle_type = VehicleType(vt_s)
            except ValueError:
                rejected.append({"line": line_no, "reason": f"unknown vehicle_type '{vt_s}'"})
                continue
        entry_reason = row.get("reason") or None
        if entry_reason and len(entry_reason) > 500:
            rejected.append({"line": line_no, "reason": "reason longer than 500 characters"})
            continue
        key = (int(gov_s), plate)
        if key in seen:
            rejected.append({"line": line_no, "reason": "duplicate of an earlier line in this file"})
            continue
        seen.add(key)
        if _existing(db, *key) is not None:
            rejected.append({"line": line_no, "reason": "already in the blacklist"})
            continue
        ensure_governorate(db, key[0])
        e = BlacklistEntry(governorate_code=key[0], plate_number=plate, reason=entry_reason,
                           vehicle_type=vehicle_type, added_by=current_user.user_id)
        db.add(e)
        db.flush()
        write_audit_log(db, current_user.user_id, "blacklist_import", target_table="blacklist_entry",
                        target_id=e.blacklist_id,
                        decision_context={"governorate_code": key[0], "plate_number": plate, "line": line_no},
                        reason=import_reason)
        accepted.append({"line": line_no, "blacklist_id": e.blacklist_id})

    write_audit_log(db, current_user.user_id, "blacklist_import_batch", target_table="blacklist_entry",
                    decision_context={"filename": (file.filename or "")[:200], "accepted": len(accepted),
                                      "rejected": len(rejected)},
                    reason=import_reason)
    db.commit()
    return {"accepted_count": len(accepted), "rejected_count": len(rejected),
            "accepted": accepted, "rejected": rejected}


# --------------------------------- alerts ---------------------------------

def _alert_out(r: BlacklistMatch) -> dict:
    return {
        "match_id": r.match_id,
        "blacklist_id": r.blacklist_id,
        "plate_read_id": r.plate_read_id,
        "match_type": r.match_type.value,
        "match_latency_ms": r.match_latency_ms,
        "matched_at": r.matched_at.isoformat() if r.matched_at else None,
        "alert_status": r.alert_status,
        "acknowledged_by": r.acknowledged_by,
        "acknowledged_at": r.acknowledged_at.isoformat() if r.acknowledged_at else None,
        "ack_note": r.ack_note,
        "resolved_by": r.resolved_by,
        "resolved_at": r.resolved_at.isoformat() if r.resolved_at else None,
        "resolution": r.resolution,
        "resolution_note": r.resolution_note,
    }


@router.get("/alerts")
def blacklist_alerts(
    alert_status: Literal["new", "acknowledged", "resolved"] | None = None,
    page: Page = Depends(page_params),
    db: Session = Depends(get_db),
    current_user: AppUser = Depends(require_roles(*ALERT_ROLES)),
):
    """AD-2.4: suspected-partial matches are included, never dropped - the
    UI is responsible for rendering them visually distinct from confirmed.
    """
    write_audit_log(db, current_user.user_id, "blacklist_alerts_view", target_table="blacklist_match")
    db.commit()
    q = db.query(BlacklistMatch)
    if alert_status is not None:
        q = q.filter(BlacklistMatch.alert_status == alert_status)
    rows = page.apply(q.order_by(BlacklistMatch.matched_at.desc(), BlacklistMatch.match_id.desc())).all()
    return [_alert_out(r) for r in rows]


class AlertAck(BaseModel):
    note: str | None = Field(default=None, max_length=1000)


class AlertResolve(BaseModel):
    outcome: Literal["true_match", "false_match", "unable_to_verify"]
    note: str = Field(min_length=REASON_MIN_LENGTH, max_length=1000)


def _get_alert(db: Session, match_id: int) -> BlacklistMatch:
    m = db.get(BlacklistMatch, match_id)
    if m is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Alert not found")
    return m


@router.post("/alerts/{match_id}/ack")
def acknowledge_alert(
    match_id: int,
    body: AlertAck,
    db: Session = Depends(get_db),
    current_user: AppUser = Depends(require_roles(*ALERT_ROLES)),
):
    m = _get_alert(db, match_id)
    if m.alert_status != "new":
        raise HTTPException(status.HTTP_409_CONFLICT, f"Alert is already {m.alert_status}")
    m.alert_status = "acknowledged"
    m.acknowledged_by = current_user.user_id
    m.acknowledged_at = datetime.now(timezone.utc)
    m.ack_note = " ".join(body.note.split()) if body.note else None
    write_audit_log(db, current_user.user_id, "blacklist_alert_ack", target_table="blacklist_match",
                    target_id=m.match_id, reason=m.ack_note)
    db.commit()
    return _alert_out(m)


@router.post("/alerts/{match_id}/resolve")
def resolve_alert(
    match_id: int,
    body: AlertResolve,
    db: Session = Depends(get_db),
    current_user: AppUser = Depends(require_roles(*ALERT_ROLES)),
):
    """Only an acknowledged alert can be closed: someone must have taken
    responsibility for it first (new -> acknowledged -> resolved)."""
    m = _get_alert(db, match_id)
    if m.alert_status != "acknowledged":
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "Alert must be acknowledged before it is resolved" if m.alert_status == "new"
                            else "Alert is already resolved")
    note = _clean_reason(body.note)
    m.alert_status = "resolved"
    m.resolved_by = current_user.user_id
    m.resolved_at = datetime.now(timezone.utc)
    m.resolution = body.outcome
    m.resolution_note = note
    write_audit_log(db, current_user.user_id, "blacklist_alert_resolve", target_table="blacklist_match",
                    target_id=m.match_id, decision_context={"outcome": body.outcome,
                                                             "match_type": m.match_type.value},
                    reason=note)
    db.commit()
    return _alert_out(m)
