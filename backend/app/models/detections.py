"""DETECTION - a plate localized in a frame by YOLOv8n."""
from datetime import datetime

from sqlalchemy import DateTime, Enum, ForeignKey, Integer, JSON, Numeric, String, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.enums import PlateColor, SyncStatus, VehicleType


class Detection(Base):
    __tablename__ = "detection"

    detection_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    camera_id: Mapped[int] = mapped_column(ForeignKey("camera.camera_id"), nullable=False, index=True)
    yolo_model_version_id: Mapped[int] = mapped_column(
        ForeignKey("model_version.model_version_id"), nullable=False
    )
    captured_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )
    # AD-8.2 - local path only; frames never leave local infrastructure
    frame_ref: Mapped[str] = mapped_column(String(500), nullable=False)
    bbox: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    yolo_confidence: Mapped[float] = mapped_column(Numeric(5, 4), nullable=False)

    # AD-2.5 - vehicle_type is derived from plate COLOUR only, never from text
    plate_color: Mapped[PlateColor | None] = mapped_column(
        Enum(PlateColor, name="plate_color"), nullable=True
    )
    vehicle_type: Mapped[VehicleType | None] = mapped_column(
        Enum(VehicleType, name="vehicle_type"), nullable=True, index=True
    )

    # AD-8.1 - offline-first: rows start local_queued, flip to synced on reconnect
    sync_status: Mapped[SyncStatus] = mapped_column(
        Enum(SyncStatus, name="sync_status"), default=SyncStatus.LOCAL_QUEUED, nullable=False
    )

    camera: Mapped["Camera"] = relationship(back_populates="detections")
    plate_read: Mapped["PlateRead | None"] = relationship(back_populates="detection", uselist=False)
    violation: Mapped["Violation | None"] = relationship(back_populates="detection", uselist=False)
