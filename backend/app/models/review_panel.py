"""3-person independent review panel.

AD-3.5 / AD-3.6: exactly three reviewers at the SAME tier (not a broadcast),
each submitting blind. The schema keeps each submission on its own row via
PANEL_ASSIGNMENT -> REVIEWER_VERIFICATION so "hidden until you submit" is
enforceable at query level rather than only in the UI.

AD-3.8: source_image_ref is stored WITH the reading - these are exactly the
hard cases, and they become retraining data.
"""
from datetime import datetime

from sqlalchemy import (
    Boolean, DateTime, Enum, ForeignKey, Integer, String, func
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.enums import PanelStatus, UserRole


class ReviewPanel(Base):
    __tablename__ = "review_panel"

    panel_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    plate_read_id: Mapped[int] = mapped_column(
        ForeignKey("plate_read.plate_read_id"), nullable=False, index=True
    )
    # escalation chain (spec 3.2): an escalated panel points at the panel it
    # came from; level 1 = the first panel for the read
    parent_panel_id: Mapped[int | None] = mapped_column(
        ForeignKey("review_panel.panel_id", name="fk_review_panel_parent"), nullable=True
    )
    level: Mapped[int] = mapped_column(Integer, default=1, server_default="1", nullable=False)
    # single tier - all three reviewers sit at the SAME permission tier
    permission_tier: Mapped[UserRole] = mapped_column(
        Enum(UserRole, name="user_role", create_type=False), nullable=False
    )
    status: Mapped[PanelStatus] = mapped_column(
        Enum(PanelStatus, name="panel_status"), default=PanelStatus.OPEN, nullable=False
    )
    adopted_plate_number: Mapped[str | None] = mapped_column(String(6), nullable=True)
    adopted_governorate_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # AD-3.7 - set only when all three disagree
    escalated_to_tier: Mapped[UserRole | None] = mapped_column(
        Enum(UserRole, name="user_role", create_type=False), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    plate_read: Mapped["PlateRead"] = relationship(back_populates="review_panels")
    assignments: Mapped[list["PanelAssignment"]] = relationship(back_populates="panel")


class PanelAssignment(Base):
    """Exactly 3 rows per panel - enforced by assignment logic, not broadcast."""
    __tablename__ = "panel_assignment"

    assignment_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    panel_id: Mapped[int] = mapped_column(ForeignKey("review_panel.panel_id"), nullable=False)
    reviewer_id: Mapped[int] = mapped_column(ForeignKey("app_user.user_id"), nullable=False)
    assigned_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # set when the reviewer missed the deadline and was replaced (spec 3.2);
    # the row is kept, never deleted
    replaced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    replaced_reason: Mapped[str | None] = mapped_column(String(50), nullable=True)

    panel: Mapped["ReviewPanel"] = relationship(back_populates="assignments")
    reviewer: Mapped["AppUser"] = relationship(back_populates="panel_assignments")
    verification: Mapped["ReviewerVerification | None"] = relationship(
        back_populates="assignment", uselist=False
    )


class ReviewerVerification(Base):
    __tablename__ = "reviewer_verification"

    verification_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    assignment_id: Mapped[int] = mapped_column(
        ForeignKey("panel_assignment.assignment_id"), nullable=False, unique=True
    )
    submitted_plate_number: Mapped[str | None] = mapped_column(String(6), nullable=True)
    submitted_governorate_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # AD-3.8 - kept with the reading; this is the future training set
    source_image_ref: Mapped[str | None] = mapped_column(String(500), nullable=True)
    exported_for_training: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    submitted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    assignment: Mapped["PanelAssignment"] = relationship(back_populates="verification")
