"""PLATE_READ - dual independent CRNN head outputs + the decision trail.

AD-2.6: confidence, threshold-in-effect and path taken are captured AT
decision time because they cannot be reconstructed afterwards. That is why
threshold_value_snapshot exists alongside the threshold_config_id FK: the
config row may later be superseded, but the value actually used must stay
frozen on this record.
"""
from datetime import datetime

from sqlalchemy import (
    Boolean, CheckConstraint, DateTime, Enum, ForeignKey, Integer, Numeric, String, func
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.enums import CrossVerifyResult, DecisionPath, ReadStatus


class PlateRead(Base):
    __tablename__ = "plate_read"
    __table_args__ = (
        # AD-2.2 - real valid range, not a digit-length rule
        CheckConstraint(
            "governorate_code IS NULL OR (governorate_code >= 1 AND governorate_code <= 22)",
            name="ck_plate_read_governorate_range",
        ),
    )

    plate_read_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    detection_id: Mapped[int] = mapped_column(
        ForeignKey("detection.detection_id"), nullable=False, unique=True
    )
    crnn_model_version_id: Mapped[int] = mapped_column(
        ForeignKey("model_version.model_version_id"), nullable=False
    )

    # AD-3.2 - two FULLY INDEPENDENT heads. Stored separately on purpose:
    # cross-verification is only meaningful if both raw readings survive.
    western_head_read: Mapped[str | None] = mapped_column(String(10), nullable=True)
    western_head_confidence: Mapped[float | None] = mapped_column(Numeric(5, 4), nullable=True)
    arabic_head_read: Mapped[str | None] = mapped_column(String(10), nullable=True)
    arabic_head_confidence: Mapped[float | None] = mapped_column(Numeric(5, 4), nullable=True)
    cross_verify_result: Mapped[CrossVerifyResult | None] = mapped_column(
        Enum(CrossVerifyResult, name="cross_verify_result"), nullable=True
    )

    # final adopted values - labeled-field semantics (AD-2.2)
    plate_number: Mapped[str | None] = mapped_column(String(6), nullable=True, index=True)
    governorate_code: Mapped[int | None] = mapped_column(
        ForeignKey("governorate.governorate_code"), nullable=True, index=True
    )

    final_confidence: Mapped[float | None] = mapped_column(Numeric(5, 4), nullable=True)
    threshold_config_id: Mapped[int | None] = mapped_column(
        ForeignKey("threshold_config.threshold_config_id"), nullable=True
    )
    # immutable copy of the threshold actually applied at decision time
    threshold_value_snapshot: Mapped[float | None] = mapped_column(Numeric(5, 4), nullable=True)

    decision_path: Mapped[DecisionPath | None] = mapped_column(
        Enum(DecisionPath, name="decision_path"), nullable=True
    )

    # AD-3.4 - consulted ONLY in the gray zone, never on every plate
    paddlex_consulted: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    paddlex_read: Mapped[str | None] = mapped_column(String(10), nullable=True)
    paddlex_agrees: Mapped[bool | None] = mapped_column(Boolean, nullable=True)

    read_status: Mapped[ReadStatus] = mapped_column(
        Enum(ReadStatus, name="read_status"), default=ReadStatus.FULL, nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    detection: Mapped["Detection"] = relationship(back_populates="plate_read")
    governorate: Mapped["Governorate | None"] = relationship(back_populates="plate_reads")
    blacklist_matches: Mapped[list["BlacklistMatch"]] = relationship(back_populates="plate_read")
    # one read can have a chain of panels after escalation (spec 3.2)
    review_panels: Mapped[list["ReviewPanel"]] = relationship(
        back_populates="plate_read", order_by="ReviewPanel.panel_id")
    incident_vehicles: Mapped[list["IncidentVehicle"]] = relationship(back_populates="plate_read")

    @property
    def review_panel(self) -> "ReviewPanel | None":
        """The latest panel of the escalation chain (None if never paneled)."""
        return self.review_panels[-1] if self.review_panels else None
