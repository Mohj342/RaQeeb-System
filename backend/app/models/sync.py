"""SYNC_QUEUE - offline-first edge buffering.

AD-8.1: Yemen's power and internet are unstable, so offline operation is the
baseline, not a fallback. Each camera-site edge node queues locally and syncs
on reconnect; the 'conflict' status exists so a failed merge surfaces rather
than silently overwriting.
"""
from datetime import datetime

from sqlalchemy import DateTime, Enum, Integer, JSON, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.enums import QueueStatus


class SyncQueue(Base):
    __tablename__ = "sync_queue"

    queue_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    edge_node_id: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    payload_type: Mapped[str] = mapped_column(String(100), nullable=False)
    payload: Mapped[dict] = mapped_column(JSON, nullable=False)
    queued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    sync_status: Mapped[QueueStatus] = mapped_column(
        Enum(QueueStatus, name="queue_status"), default=QueueStatus.QUEUED, nullable=False, index=True
    )
