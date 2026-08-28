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
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.rbac import ALL_ROLES, require_roles
from app.models.enums import PanelStatus
from app.models.organization import AppUser
from app.models.review_panel import PanelAssignment, ReviewPanel, ReviewerVerification

router = APIRouter(prefix="/review_panel", tags=["review_panel"])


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
            "submitted_plate_number": a.verification.submitted_plate_number if (a.verification and show_value) else None,
        })

    return {
        "panel_id": panel.panel_id,
        "status": panel.status.value,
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

    verification = ReviewerVerification(
        assignment_id=assignment_id,
        submitted_plate_number=body.submitted_plate_number,
        submitted_governorate_code=body.submitted_governorate_code,
    )
    db.add(verification)
    db.commit()
    db.refresh(verification)
    return {"verification_id": verification.verification_id}
