"""Cameras, model versions, threshold configs."""
from datetime import datetime

from sqlalchemy import (
    Boolean, DateTime, Enum, ForeignKey, Integer, JSON, Numeric, String, func
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.enums import LocationSensitivity, ModelType, ThresholdModule


class Camera(Base):
    __tablename__ = "camera"

    camera_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    zone_id: Mapped[int] = mapped_column(ForeignKey("zone.zone_id"), nullable=False)
    latitude: Mapped[float] = mapped_column(Numeric(10, 7), nullable=False)
    longitude: Mapped[float] = mapped_column(Numeric(10, 7), nullable=False)
    location_sensitivity: Mapped[LocationSensitivity] = mapped_column(
        Enum(LocationSensitivity, name="location_sensitivity"),
        default=LocationSensitivity.NORMAL,
        nullable=False,
    )
    # AD-4.2 - time-of-day coupled WITH location context, not independent
    time_sensitivity_profile: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    stream_url: Mapped[str] = mapped_column(String(500), nullable=False)
    # AD-6.5 - 30s rolling circular buffer per camera
    ring_buffer_seconds: Mapped[int] = mapped_column(Integer, default=30, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    # reported by the edge node via POST /edge/heartbeat (spec 2.3)
    last_heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_frame_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    zone: Mapped["Zone"] = relationship(back_populates="cameras")
    detections: Mapped[list["Detection"]] = relationship(back_populates="camera")
    incidents: Mapped[list["Incident"]] = relationship(back_populates="camera")


class ModelVersion(Base):
    """AD-8.4 - model versions are first-class records.

    Every detection / read / incident references the version that produced it,
    so results are never silently compared across different models.
    """
    __tablename__ = "model_version"

    model_version_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    model_type: Mapped[ModelType] = mapped_column(Enum(ModelType, name="model_type"), nullable=False)
    version_tag: Mapped[str] = mapped_column(String(100), nullable=False)
    eval_metrics: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    deployed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class ThresholdConfig(Base):
    """AD-2.7 - versioned per module, independently adjustable (super-admin only)."""
    __tablename__ = "threshold_config"

    threshold_config_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    module: Mapped[ThresholdModule] = mapped_column(
        Enum(ThresholdModule, name="threshold_module"), nullable=False
    )
    auto_pass_threshold: Mapped[float] = mapped_column(Numeric(5, 4), nullable=False)
    # below auto_pass and above gray_zone_low => PaddleX consultation (AD-3.4)
    gray_zone_low: Mapped[float] = mapped_column(Numeric(5, 4), nullable=False)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("app_user.user_id"), nullable=True)
    effective_from: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
