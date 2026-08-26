"""Incident detection - the SEPARATE fast path.

AD-5.1: incidents never enter the severity-ranked queue. They interrupt.
AD-5.3: escalation logic is INVERTED vs. plates - uncertainty means send now
and verify after, so the internal threshold is deliberately low.
AD-6.8: two independent threshold FKs (internal vs medical) because a false
internal alarm costs a minute while a false medical alarm dispatches an
ambulance that someone else then does not have.
AD-5.5: plate_read_id on INCIDENT_VEHICLE is nullable on purpose - a failed
ALPR read must never discard the incident itself.
"""
from datetime import datetime

from sqlalchemy import DateTime, Enum, ForeignKey, Integer, Numeric, String, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.enums import IncidentStatus


class Incident(Base):
    __tablename__ = "incident"

    incident_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    camera_id: Mapped[int] = mapped_column(ForeignKey("camera.camera_id"), nullable=False, index=True)
    cnn_model_version_id: Mapped[int | None] = mapped_column(
        ForeignKey("model_version.model_version_id"), nullable=True
    )
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )

    # AD-5.4 - two-stage hybrid: cheap motion filter, then CNN on flagged clips only
    motion_anomaly_score: Mapped[float | None] = mapped_column(Numeric(6, 4), nullable=True)
    cnn_confidence: Mapped[float | None] = mapped_column(Numeric(5, 4), nullable=True)

    internal_threshold_config_id: Mapped[int | None] = mapped_column(
        ForeignKey("threshold_config.threshold_config_id"), nullable=True
    )
    medical_threshold_config_id: Mapped[int | None] = mapped_column(
        ForeignKey("threshold_config.threshold_config_id"), nullable=True
    )

    # AD-5.2 - <= 5000ms target, measured rather than assumed
    alert_latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[IncidentStatus] = mapped_column(
        Enum(IncidentStatus, name="incident_status"), default=IncidentStatus.ALERTING, nullable=False
    )
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    camera: Mapped["Camera"] = relationship(back_populates="incidents")
    clip: Mapped["IncidentClip | None"] = relationship(back_populates="incident", uselist=False)
    vehicles: Mapped[list["IncidentVehicle"]] = relationship(back_populates="incident")
    acks: Mapped[list["IncidentAck"]] = relationship(back_populates="incident")
    escalation_attempts: Mapped[list["EscalationAttempt"]] = relationship(back_populates="incident")


class IncidentClip(Base):
    """AD-6.6 - deliberately compressed. A decision tool, not an archive."""
    __tablename__ = "incident_clip"

    clip_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    incident_id: Mapped[int] = mapped_column(
        ForeignKey("incident.incident_id"), nullable=False, unique=True
    )
    low_res_link: Mapped[str] = mapped_column(String(500), nullable=False)
    # full-quality original never leaves local infrastructure (AD-8.2)
    full_res_local_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    # AD-6.5 - drawn from the camera's 30s ring buffer
    pre_seconds: Mapped[int] = mapped_column(Integer, default=10, nullable=False)
    post_seconds: Mapped[int] = mapped_column(Integer, default=10, nullable=False)
    # AD-6.7 - auto-deletion after case close or retention period
    retention_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    incident: Mapped["Incident"] = relationship(back_populates="clip")


class IncidentVehicle(Base):
    __tablename__ = "incident_vehicle"

    incident_vehicle_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    incident_id: Mapped[int] = mapped_column(ForeignKey("incident.incident_id"), nullable=False)
    # nullable: AD-5.5 - a failed plate read never discards the incident
    plate_read_id: Mapped[int | None] = mapped_column(
        ForeignKey("plate_read.plate_read_id"), nullable=True
    )

    incident: Mapped["Incident"] = relationship(back_populates="vehicles")
    plate_read: Mapped["PlateRead | None"] = relationship(back_populates="incident_vehicles")


class IncidentAck(Base):
    """AD-1.7 / AD-5.6 - everyone in the camera's zone, regardless of role."""
    __tablename__ = "incident_ack"

    ack_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    incident_id: Mapped[int] = mapped_column(ForeignKey("incident.incident_id"), nullable=False)
    user_id: Mapped[int] = mapped_column(ForeignKey("app_user.user_id"), nullable=False)
    acknowledged_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    incident: Mapped["Incident"] = relationship(back_populates="acks")
