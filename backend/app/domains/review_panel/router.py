"""3-person independent review panel (AD-3.5).

rbac_matrix.md row implemented here:
  - Serve on 3-person plate-review panel (at own tier): ALL roles.

Beyond the role gate, two real authorization/business rules from AD-3.5/3.6
are enforced here, not just documented:
  - You can only submit YOUR OWN assignment (reviewer_id must match the
    caller) - never someone else's, regardless of role.
  - Other reviewers' submitted values stay hidden from a GET until the
    caller has submitted their own (or the panel is no longer OPEN) -
    "hidden until independent submission" enforced at query level, not
    left to the frontend to hide.
"""
import csv
import io
from collections import Counter
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.audit import required_reason_query, write_audit_log
from app.core.config import settings
from app.core.database import get_db
from app.core.pagination import Page, page_params
from app.domains.plate_reads.logic import Candidate
from app.domains.plate_reads.service import (
    create_review_panel, ensure_governorate, match_blacklist, next_tier, push_match_alerts,
    replace_overdue_reviewers,
)
from app.core.rbac import ALL_ROLES, require_roles
from app.models.enums import DecisionPath, PanelStatus, ReadStatus, UserRole
from app.models.organization import AppUser
from app.models.review_panel import PanelAssignment, ReviewPanel, ReviewerVerification

router = APIRouter(prefix="/review_panel", tags=["review_panel"])


@router.get("/mine")
def my_open_assignments(
    page: Page = Depends(page_params),
    db: Session = Depends(get_db),
    current_user: AppUser = Depends(require_roles(*ALL_ROLES)),
):
    """The caller's own panel assignments that still await their answer."""
    q = (
        db.query(PanelAssignment)
        .join(ReviewPanel, PanelAssignment.panel_id == ReviewPanel.panel_id)
        .filter(PanelAssignment.reviewer_id == current_user.user_id, ReviewPanel.status == PanelStatus.OPEN,
                ~PanelAssignment.verification.has(), PanelAssignment.replaced_at.is_(None))
        .order_by(PanelAssignment.assignment_id.desc())
    )
    rows = page.apply(q).all()
    return [
        {"assignment_id": a.assignment_id, "panel_id": a.panel_id, "plate_read_id": a.panel.plate_read_id,
         "camera_id": a.panel.plate_read.detection.camera_id}
        for a in rows if a.verification is None
    ]


@router.get("/assignments/{assignment_id}/image")
def assignment_image(
    assignment_id: int,
    db: Session = Depends(get_db),
    current_user: AppUser = Depends(require_roles(*ALL_ROLES)),
):
    """The plate crop for a reviewer's OWN assignment (served from local
    disk, AD-8.2). The model's readings are deliberately NOT returned, so
    the reviewer reads the plate independently (AD-3.6)."""
    a = db.get(PanelAssignment, assignment_id)
    if a is None or a.reviewer_id != current_user.user_id or a.replaced_at is not None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Assignment not found")
    frame_ref = a.panel.plate_read.detection.frame_ref
    path = (settings.evidence_root / frame_ref.replace("_frame.jpg", "_crop.jpg")).resolve()
    if settings.evidence_root.resolve() not in path.parents or not path.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Evidence image not found on this server")
    return FileResponse(path, media_type="image/jpeg")


@router.get("/{panel_id}")
def get_panel(
    panel_id: int,
    db: Session = Depends(get_db),
    current_user: AppUser = Depends(require_roles(*ALL_ROLES)),
):
    panel = db.get(ReviewPanel, panel_id)
    if panel is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Panel not found")

    my_assignment = (
        db.query(PanelAssignment)
        .filter(PanelAssignment.panel_id == panel_id, PanelAssignment.reviewer_id == current_user.user_id)
        .one_or_none()
    )
    i_have_submitted = my_assignment is not None and my_assignment.verification is not None
    reveal_others = i_have_submitted or panel.status != PanelStatus.OPEN

    assignments_out = []
    for a in panel.assignments:
        is_me = a.reviewer_id == current_user.user_id
        show_value = is_me or reveal_others
        assignments_out.append({
            "assignment_id": a.assignment_id,
            "reviewer_id": a.reviewer_id,
            "is_me": is_me,
            "has_submitted": a.verification is not None,
            "replaced": a.replaced_at is not None,
            "submitted_plate_number": a.verification.submitted_plate_number if (a.verification and show_value) else None,
        })

    return {
        "panel_id": panel.panel_id,
        "status": panel.status.value,
        "permission_tier": panel.permission_tier.value,
        "level": panel.level,
        "parent_panel_id": panel.parent_panel_id,
        "assignments": assignments_out,
    }


class VerificationSubmit(BaseModel):
    submitted_plate_number: str | None = None
    submitted_governorate_code: int | None = None


@router.post("/assignments/{assignment_id}/verify", status_code=status.HTTP_201_CREATED)
def submit_verification(
    assignment_id: int,
    body: VerificationSubmit,
    db: Session = Depends(get_db),
    current_user: AppUser = Depends(require_roles(*ALL_ROLES)),
):
    assignment = db.get(PanelAssignment, assignment_id)
    if assignment is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Assignment not found")

    # own-assignment-only check - a role gate alone would let any officer
    # submit on behalf of another reviewer, which defeats independent review
    if assignment.reviewer_id != current_user.user_id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "You can only submit your own panel assignment")

    if assignment.verification is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "This assignment has already been submitted")
    if assignment.replaced_at is not None:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "This assignment was reassigned after the response deadline")

    if body.submitted_governorate_code is not None and not (1 <= body.submitted_governorate_code <= 22):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Governorate code must be 1..22 (AD-2.2)")
    if body.submitted_plate_number is not None and not (
        body.submitted_plate_number.isdigit() and 1 <= len(body.submitted_plate_number) <= 6
    ):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Plate number must be 1..6 digits (AD-2.2)")

    panel = assignment.panel
    if panel.status != PanelStatus.OPEN:
        raise HTTPException(status.HTTP_409_CONFLICT, "This panel is already closed")

    read = panel.plate_read
    verification = ReviewerVerification(
        assignment_id=assignment_id,
        submitted_plate_number=body.submitted_plate_number,
        submitted_governorate_code=body.submitted_governorate_code,
        # AD-3.8 - the hard case is kept WITH its image for retraining
        source_image_ref=read.detection.frame_ref if read and read.detection else None,
    )
    db.add(verification)
    db.flush()
    db.refresh(panel)

    outcome = _resolve_panel(db, panel)
    db.commit()
    db.refresh(verification)
    return {"verification_id": verification.verification_id, "panel_status": panel.status.value, **outcome}


def _resolve_panel(db: Session, panel: ReviewPanel) -> dict:
    """AD-3.7: two matching answers out of three adopt the reading and close
    the panel; three different answers escalate it one tier up."""
    # queried fresh (not via possibly-stale relationship caches)
    rows = (
        db.query(ReviewerVerification)
        .join(PanelAssignment, ReviewerVerification.assignment_id == PanelAssignment.assignment_id)
        .filter(PanelAssignment.panel_id == panel.panel_id)
        .all()
    )
    answers = [(v.submitted_governorate_code, v.submitted_plate_number) for v in rows]
    agreed = next((ans for ans, n in Counter(answers).items() if n >= 2), None)
    read = panel.plate_read
    camera = read.detection.camera

    if agreed is not None:
        gov, plate = agreed
        panel.status = PanelStatus.RESOLVED_2OF3
        panel.adopted_governorate_code = gov
        panel.adopted_plate_number = plate
        panel.resolved_at = datetime.now(timezone.utc)
        read.decision_path = DecisionPath.PANEL_RESOLVED
        matches = []
        if gov is not None and plate:
            ensure_governorate(db, gov)
            read.governorate_code, read.plate_number, read.read_status = gov, plate, ReadStatus.FULL
            matches = match_blacklist(db, read, [Candidate(gov, plate)], confirmed=True)
        elif plate:
            read.governorate_code, read.plate_number, read.read_status = None, plate, ReadStatus.PARTIAL_PLATE_ONLY
            matches = match_blacklist(db, read, [Candidate(None, plate)], confirmed=False)
        else:
            read.governorate_code, read.plate_number, read.read_status = None, None, ReadStatus.FAILED
        write_audit_log(db, None, "review_panel_resolved", target_table="review_panel", target_id=panel.panel_id,
                        decision_context={"adopted": {"gov": gov, "plate": plate}, "answers": len(answers)})
        db.commit()
        push_match_alerts(db, matches, camera.camera_id, camera.zone_id)
        return {"adopted_governorate_code": gov, "adopted_plate_number": plate}

    if len(answers) >= 3:
        panel.status = PanelStatus.ESCALATED_ALL_DISAGREE
        panel.escalated_to_tier = next_tier(panel.permission_tier)
        panel.resolved_at = datetime.now(timezone.utc)
        read.decision_path = DecisionPath.PANEL_ESCALATED
        # spec 3.2: the escalation creates the next-tier panel at once, by
        # the same rules (3 reviewers, own zone first, answers hidden). At
        # the top tier, or with fewer than 3 eligible users, no panel is
        # faked - create_review_panel audits the shortfall.
        child = None
        if panel.escalated_to_tier is not None:
            child = create_review_panel(db, read, camera.zone_id, tier=panel.escalated_to_tier, parent=panel)
        write_audit_log(db, None, "review_panel_escalated", target_table="review_panel", target_id=panel.panel_id,
                        decision_context={"to_tier": panel.escalated_to_tier.value if panel.escalated_to_tier else None,
                                          "child_panel_id": child.panel_id if child else None})
        return {"escalated_to_tier": panel.escalated_to_tier.value if panel.escalated_to_tier else None,
                "child_panel_id": child.panel_id if child else None}

    return {}


# --------------------------- maintenance / export ---------------------------

@router.post("/maintenance/replace-overdue")
def run_replace_overdue(
    db: Session = Depends(get_db),
    current_user: AppUser = Depends(require_roles(UserRole.SUPER_ADMIN)),
):
    """Runs the reviewer-timeout check now (it also runs in the background
    every panel_check_interval_seconds)."""
    done = replace_overdue_reviewers(db)
    write_audit_log(db, current_user.user_id, "panel_timeout_check_manual", target_table="panel_assignment",
                    decision_context={"replaced": sum(1 for d in done if d["replaced"]),
                                      "unavailable": sum(1 for d in done if not d["replaced"])})
    db.commit()
    return {"results": done}


GOLDEN_COLUMNS = ["image_path", "governorate", "plate_number", "panel_id", "plate_read_id", "resolved_at"]


@router.get("/export/golden.csv")
def export_golden(
    reason: str = Depends(required_reason_query),
    include_already_exported: bool = False,
    db: Session = Depends(get_db),
    current_user: AppUser = Depends(require_roles(UserRole.SUPER_ADMIN)),
):
    """Spec 3.2 / AD-3.8: readings settled 2-of-3 by a human panel, as
    training data. Only FULL adoptions (governorate AND plate) are exported:
    the training target is governorate followed by plate. image_path is the
    plate crop next to the frame (same convention as the reviewer image).
    Every reviewer verification of an exported panel is flagged
    exported_for_training, so the next export does not repeat it (unless
    include_already_exported=true). The export itself is audited."""
    panels = (db.query(ReviewPanel)
              .filter(ReviewPanel.status == PanelStatus.RESOLVED_2OF3,
                      ReviewPanel.adopted_governorate_code.is_not(None),
                      ReviewPanel.adopted_plate_number.is_not(None))
              .order_by(ReviewPanel.panel_id).all())
    rows, flagged = [], 0
    for p in panels:
        vs = [a.verification for a in p.assignments if a.verification is not None]
        if not include_already_exported and vs and all(v.exported_for_training for v in vs):
            continue
        frame_ref = p.plate_read.detection.frame_ref if p.plate_read and p.plate_read.detection else ""
        rows.append({
            "image_path": frame_ref.replace("_frame.jpg", "_crop.jpg"),
            "governorate": p.adopted_governorate_code,
            "plate_number": p.adopted_plate_number,
            "panel_id": p.panel_id,
            "plate_read_id": p.plate_read_id,
            "resolved_at": p.resolved_at.isoformat() if p.resolved_at else "",
        })
        for v in vs:
            if not v.exported_for_training:
                v.exported_for_training = True
                flagged += 1

    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=GOLDEN_COLUMNS)
    w.writeheader()
    w.writerows(rows)
    write_audit_log(db, current_user.user_id, "golden_export", target_table="review_panel",
                    decision_context={"rows": len(rows), "verifications_flagged": flagged,
                                      "include_already_exported": include_already_exported},
                    reason=reason)
    db.commit()
    return Response(content="\ufeff" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="golden_readings.csv"'})
