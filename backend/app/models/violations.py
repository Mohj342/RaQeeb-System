"""Violations + versioned severity weights.

AD-4.1: severity is a continuous SCORE, not a binary flag - officers work a
ranked queue instead of drowning in thousands of equal alerts.

AD-4.4: every violation stores the exact weight-config VERSION it was scored
under. Without that, two violations months apart get silently compared under
different criteria.
"""
from datetime import datetime

from sqlalchemy import (
    Boolean, DateTime, Enum, ForeignKey, Integer, JSON, Numeric, String, func
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.enums import ViolationStatus


class SeverityWeightConfig(Base):
    """AD-4.3 - fixed values with periodic HUMAN-REVIEWED updates.

    Automatic learning from officer behaviour is deliberately rejected: it
    would institutionalize whatever bias the officers already have.
    """
    __tablename__ = "severity_weight_config"

    weight_config_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    version_number: Mapped[int] = mapped_column(Integer, nullable=False, unique=True)
    # AD-4.5 - extensible to factors not yet specified, without a redeploy
    weights: Mapped[dict] = mapped_column(JSON, nullable=False)
    approved_by: Mapped[int | None] = mapped_column(ForeignKey("app_user.user_id"), nullable=True)
    previous_version_id: Mapped[int | None] = mapped_column(
        ForeignKey("severity_weight_config.weight_config_id"), nullable=True
    )
    change_note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    effective_from: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    violations: Mapped[list["Violation"]] = relationship(back_populates="weight_config")
    previous_version: Mapped["SeverityWeightConfig | None"] = relationship(remote_side=[weight_config_id])


class Violation(Base):
    __tablename__ = "violation"

    violation_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    detection_id: Mapped[int] = mapped_column(
        ForeignKey("detection.detection_id"), nullable=False, unique=True
    )
    camera_id: Mapped[int] = mapped_column(ForeignKey("camera.camera_id"), nullable=False)
    # AD-1.2 - drives the traffic officer's geographic visibility scope
    zone_id: Mapped[int] = mapped_column(ForeignKey("zone.zone_id"), nullable=False, index=True)
    violation_type: Mapped[str] = mapped_column(String(100), nullable=False)

    severity_score: Mapped[float] = mapped_column(Numeric(6, 4), nullable=False, index=True)
    weight_config_id: Mapped[int] = mapped_column(
        ForeignKey("severity_weight_config.weight_config_id"), nullable=False
    )

    # AD-4.2 - all four describe CONTEXT, never the vehicle or its owner
    congestion_factor: Mapped[float | None] = mapped_column(Numeric(6, 4), nullable=True)
    flow_impact_factor: Mapped[float | None] = mapped_column(Numeric(6, 4), nullable=True)
    location_factor: Mapped[float | None] = mapped_column(Numeric(6, 4), nullable=True)
    time_location_factor: Mapped[float | None] = mapped_column(Numeric(6, 4), nullable=True)
    extra_factors: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    status: Mapped[ViolationStatus] = mapped_column(
        Enum(ViolationStatus, name="violation_status"), default=ViolationStatus.OPEN, nullable=False
    )
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    detection: Mapped["Detection"] = relationship(back_populates="violation")
    zone: Mapped["Zone"] = relationship(back_populates="violations")
    weight_config: Mapped["SeverityWeightConfig"] = relationship(back_populates="violations")
