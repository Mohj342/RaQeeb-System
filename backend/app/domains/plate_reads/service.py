"""DB-side steps of the plate pipeline: model-version registry, threshold
lookup, composite-key blacklist matching (AD-2.1/2.3), panel creation
(AD-3.5) and pushing alerts. Shared by the ingest endpoint and by the
review panel when a 2-of-3 decision adopts a reading.
"""
import random
import time
from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, or_
from sqlalchemy.orm import Session

from app.core.audit import write_audit_log
from app.core.config import settings
from app.core.realtime import hub
from app.domains.plate_reads.logic import Candidate
from app.models.blacklist import BlacklistEntry, BlacklistMatch
from app.models.cameras import ModelVersion, ThresholdConfig
from app.models.enums import MatchType, ModelType, PanelStatus, ThresholdModule, UserRole
from app.models.organization import AppUser, Governorate
from app.models.plate_reads import PlateRead
from app.models.review_panel import PanelAssignment, ReviewPanel

ALERT_ROLES = {UserRole.SECURITY_OFFICER, UserRole.SUPER_ADMIN}
FEED_ROLES = set(UserRole)
TIER_ORDER = [UserRole.TRAFFIC_OFFICER, UserRole.SECURITY_OFFICER, UserRole.MANAGER, UserRole.SUPER_ADMIN]


def get_or_create_model_version(db: Session, model_type: ModelType, tag: str) -> ModelVersion:
    """AD-8.4 - every result references the exact model version that made it."""
    row = (
        db.query(ModelVersion)
        .filter(ModelVersion.model_type == model_type, ModelVersion.version_tag == tag)
        .one_or_none()
    )
    if row is None:
        row = ModelVersion(model_type=model_type, version_tag=tag, is_active=True)
        db.add(row)
        db.flush()
    return row


def active_plate_threshold(db: Session) -> tuple[int | None, float, float]:
    """(threshold_config_id, auto_pass, gray_low) actually in effect now."""
    row = (
        db.query(ThresholdConfig)
        .filter(ThresholdConfig.module == ThresholdModule.PLATE_READ, ThresholdConfig.is_active.is_(True),
                # a row scheduled for the future is not in effect yet (spec 3.3)
                ThresholdConfig.effective_from <= datetime.now(timezone.utc))
        .order_by(ThresholdConfig.effective_from.desc(), ThresholdConfig.threshold_config_id.desc())
        .first()
    )
    if row is None:
        return None, settings.default_plate_auto_pass, settings.default_plate_gray_low
    return row.threshold_config_id, float(row.auto_pass_threshold), float(row.gray_zone_low)


def ensure_governorate(db: Session, code: int) -> None:
    """plate_read.governorate_code is a FK. The 22 codes are fixed (AD-2.2);
    if the lookup row was never seeded, create it with a code-only label so
    a valid read is never lost. The Arabic name can be filled in later."""
    if db.get(Governorate, code) is None:
        db.add(Governorate(governorate_code=code, name_ar=f"رمز المحافظة {code}"))
        db.flush()


def match_blacklist(db: Session, read: PlateRead, candidates: list[Candidate], confirmed: bool) -> list[BlacklistMatch]:
    """Composite-key lookup (AD-2.1). A candidate without a governorate is a
    plate-only partial read and can only ever produce a SUSPECTED match
    (AD-2.4). Latency is measured around the lookup itself (AD-2.3)."""
    if not candidates:
        return []
    conds = []
    for c in candidates:
        if c.governorate_code is None:
            conds.append(BlacklistEntry.plate_number == c.plate_number)
        else:
            conds.append(and_(BlacklistEntry.governorate_code == c.governorate_code,
                              BlacklistEntry.plate_number == c.plate_number))
    t0 = time.perf_counter()
    hits = db.query(BlacklistEntry).filter(BlacklistEntry.is_active.is_(True), or_(*conds)).all()
    latency_ms = int(round((time.perf_counter() - t0) * 1000))

    already = {m.blacklist_id: m for m in read.blacklist_matches}
    out = []
    for e in hits:
        exact = confirmed and any(
            c.governorate_code == e.governorate_code and c.plate_number == e.plate_number for c in candidates
        )
        prev = already.get(e.blacklist_id)
        if prev is not None:
            # a suspected match becomes confirmed once the reading is adopted
            # (e.g. by a 2-of-3 panel decision) - same row, upgraded
            if exact and prev.match_type == MatchType.SUSPECTED_PARTIAL:
                prev.match_type = MatchType.CONFIRMED_FULL
                prev.alert_sent_at = None
                out.append(prev)
            continue
        m = BlacklistMatch(
            plate_read_id=read.plate_read_id,
            blacklist_id=e.blacklist_id,
            match_type=MatchType.CONFIRMED_FULL if exact else MatchType.SUSPECTED_PARTIAL,
            match_latency_ms=latency_ms,
        )
        db.add(m)
        out.append(m)
    db.flush()
    return out


def push_match_alerts(db: Session, matches: list[BlacklistMatch], camera_id: int, zone_id: int | None) -> None:
    for m in matches:
        e = db.get(BlacklistEntry, m.blacklist_id)
        event = {
            "type": "blacklist_match",
            "match_id": m.match_id,
            "match_type": m.match_type.value,
            "plate_read_id": m.plate_read_id,
            "camera_id": camera_id,
            "governorate_code": e.governorate_code,
            "plate_number": e.plate_number,
            "reason": e.reason,
            "match_latency_ms": m.match_latency_ms,
            "at": datetime.now(timezone.utc).isoformat(),
        }
        if hub.publish(event, ALERT_ROLES, zone_id) > 0:
            m.alert_sent_at = datetime.now(timezone.utc)
        write_audit_log(db, None, "blacklist_match_auto", target_table="blacklist_match", target_id=m.match_id,
                        decision_context={"match_type": m.match_type.value, "latency_ms": m.match_latency_ms,
                                          "pushed": m.alert_sent_at is not None})


def _pick_reviewers(db: Session, tier: UserRole, zone_id: int | None, exclude: set[int], n: int) -> list[AppUser]:
    """n active users of `tier`, own zone first (AD-3.5), never anyone in
    `exclude` (already on this panel / its chain)."""
    pool = [u for u in db.query(AppUser).filter(AppUser.role == tier, AppUser.is_active.is_(True)).all()
            if u.user_id not in exclude]
    same_zone = [u for u in pool if zone_id is not None and u.zone_id == zone_id]
    others = [u for u in pool if u not in same_zone]
    random.shuffle(same_zone)
    random.shuffle(others)
    return (same_zone + others)[:n]


def create_review_panel(db: Session, read: PlateRead, zone_id: int | None, tier: UserRole | None = None,
                        parent: ReviewPanel | None = None) -> ReviewPanel | None:
    """AD-3.5: exactly three reviewers at the SAME tier, never a broadcast.
    Prefers reviewers from the camera's own zone. With fewer than three
    eligible users no panel is faked - the shortfall is audited instead.
    With `parent` (spec 3.2) this is the escalated panel one tier up: same
    rules, linked to the panel it came from, answers again hidden."""
    tier = tier or UserRole(settings.review_panel_tier)
    chosen = _pick_reviewers(db, tier, zone_id, exclude=set(), n=3)
    if len(chosen) < 3:
        eligible = db.query(AppUser).filter(AppUser.role == tier, AppUser.is_active.is_(True)).count()
        write_audit_log(db, None, "review_panel_not_created", target_table="plate_read", target_id=read.plate_read_id,
                        decision_context={"tier": tier.value, "eligible_reviewers": eligible,
                                          "parent_panel_id": parent.panel_id if parent else None})
        return None
    panel = ReviewPanel(plate_read_id=read.plate_read_id, permission_tier=tier,
                        parent_panel_id=parent.panel_id if parent else None,
                        level=(parent.level + 1) if parent else 1)
    db.add(panel)
    db.flush()
    for u in chosen:
        db.add(PanelAssignment(panel_id=panel.panel_id, reviewer_id=u.user_id))
    db.flush()
    write_audit_log(db, None, "review_panel_created", target_table="review_panel", target_id=panel.panel_id,
                    decision_context={"tier": tier.value, "reviewers": [u.user_id for u in chosen],
                                      "level": panel.level,
                                      "parent_panel_id": parent.panel_id if parent else None})
    return panel


def replace_overdue_reviewers(db: Session, now: datetime | None = None) -> list[dict]:
    """Spec 3.2: an OPEN panel's reviewer who has not answered within
    panel_response_timeout_minutes is replaced by another active reviewer of
    the same tier (own zone first) who is not already on that panel. The
    old assignment is kept and marked; every replacement is audited. If no
    replacement exists the reviewer stays and the shortfall is audited once
    per run. Returns what was done. Caller commits."""
    now = now or datetime.now(timezone.utc)
    deadline = now - timedelta(minutes=settings.panel_response_timeout_minutes)
    done: list[dict] = []
    overdue = (
        db.query(PanelAssignment)
        .join(ReviewPanel, PanelAssignment.panel_id == ReviewPanel.panel_id)
        .filter(ReviewPanel.status == PanelStatus.OPEN, PanelAssignment.replaced_at.is_(None),
                PanelAssignment.assigned_at <= deadline, ~PanelAssignment.verification.has())
        .order_by(PanelAssignment.assignment_id)
        .all()
    )
    for a in overdue:
        panel = a.panel
        # queried fresh every time: a replacement added earlier in this same
        # run must count as "on the panel" (a relationship cache would miss
        # it and the same spare reviewer could be assigned twice)
        on_panel = {rid for (rid,) in db.query(PanelAssignment.reviewer_id)
                    .filter(PanelAssignment.panel_id == panel.panel_id)}
        zone_id = panel.plate_read.detection.camera.zone_id if panel.plate_read and panel.plate_read.detection else None
        pick = _pick_reviewers(db, panel.permission_tier, zone_id, exclude=on_panel, n=1)
        if not pick:
            write_audit_log(db, None, "panel_reviewer_replacement_unavailable", target_table="panel_assignment",
                            target_id=a.assignment_id, decision_context={"panel_id": panel.panel_id,
                                                                         "tier": panel.permission_tier.value})
            done.append({"assignment_id": a.assignment_id, "replaced": False})
            continue
        a.replaced_at = now
        a.replaced_reason = "timeout"
        new = PanelAssignment(panel_id=panel.panel_id, reviewer_id=pick[0].user_id, assigned_at=now)
        db.add(new)
        db.flush()
        write_audit_log(db, None, "panel_reviewer_replaced", target_table="panel_assignment",
                        target_id=a.assignment_id,
                        decision_context={"panel_id": panel.panel_id, "old_reviewer": a.reviewer_id,
                                          "new_reviewer": pick[0].user_id, "new_assignment_id": new.assignment_id,
                                          "timeout_minutes": settings.panel_response_timeout_minutes})
        done.append({"assignment_id": a.assignment_id, "replaced": True, "new_assignment_id": new.assignment_id})
    return done


def next_tier(tier: UserRole) -> UserRole | None:
    i = TIER_ORDER.index(tier)
    return TIER_ORDER[i + 1] if i + 1 < len(TIER_ORDER) else None
