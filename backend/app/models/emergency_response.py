"""Emergency response - abstract responder entities + sequential escalation.

AD-6.1: RESPONDER_ENTITY is deliberately abstract. entity_type
(police_station / hospital / health_center) is a DATA field and business
logic must NEVER branch on it - adding a hospital later is one table row.

AD-7.3 / AD-7.5: channel_type is the adapter-registry key, and channel_config
holds everything needed to deliver. New code is required only for a genuinely
new channel TYPE, and then only the adapter itself.

AD-6.4: the system documents, it never judges. ESCALATION_ATTEMPT.neutral_log
and DELIVERY_RECEIPT together distinguish "never delivered" from "delivered
but unacknowledged" - the distinction a medical board or judge actually needs.
"""
from datetime import datetime

from sqlalchemy import (
    Boolean, DateTime, Enum, ForeignKey, Integer, JSON, Numeric, String, func
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.enums import AckState, ChannelType, ResponderEntityType


class NotificationChannelConfig(Base):
    """Adapter registry table (AD-7.2)."""
    __tablename__ = "notification_channel_config"

    channel_config_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    channel_type: Mapped[ChannelType] = mapped_column(
        Enum(ChannelType, name="channel_type"), nullable=False, unique=True
    )
    adapter_name: Mapped[str] = mapped_column(String(100), nullable=False)
    # only internal_dashboard is active now; mock is wired for external-path testing
    is_activated: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    config_schema: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class ResponderEntity(Base):
    __tablename__ = "responder_entity"

    entity_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    # DATA distinction only - never branched on (AD-6.1)
    entity_type: Mapped[ResponderEntityType] = mapped_column(
        Enum(ResponderEntityType, name="responder_entity_type"), nullable=False
    )
    latitude: Mapped[float] = mapped_column(Numeric(10, 7), nullable=False)
    longitude: Mapped[float] = mapped_column(Numeric(10, 7), nullable=False)

    channel_type: Mapped[ChannelType] = mapped_column(
        Enum(ChannelType, name="channel_type", create_type=False), nullable=False
    )
    channel_config: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # AD-6.9 - per-entity key for POST /api/v1/incident-alert
    api_key_hash: Mapped[str | None] = mapped_column(String(255), nullable=True)
    availability_status: Mapped[str | None] = mapped_column(String(50), nullable=True)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("app_user.user_id"), nullable=True)

    escalation_attempts: Mapped[list["EscalationAttempt"]] = relationship(back_populates="entity")


class EscalationAttempt(Base):
    """AD-6.2 - SEQUENTIAL to the single nearest entity. Never a broadcast."""
    __tablename__ = "escalation_attempt"

    attempt_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    incident_id: Mapped[int] = mapped_column(ForeignKey("incident.incident_id"), nullable=False)
    entity_id: Mapped[int] = mapped_column(
        ForeignKey("responder_entity.entity_id"), nullable=False
    )
    sequence_number: Mapped[int] = mapped_column(Integer, nullable=False)
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    timer_seconds: Mapped[int] = mapped_column(Integer, default=90, nullable=False)

    ack_state: Mapped[AckState] = mapped_column(
        Enum(AckState, name="ack_state"), default=AckState.PENDING, nullable=False
    )
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # prior entity is notified when the incident moves on (AD-6.2)
    reassigned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # AD-6.4 - Sent / Delivered / Acknowledged / Reassigned phrasing only
    neutral_log: Mapped[str | None] = mapped_column(String(1000), nullable=True)

    incident: Mapped["Incident"] = relationship(back_populates="escalation_attempts")
    entity: Mapped["ResponderEntity"] = relationship(back_populates="escalation_attempts")
    receipt: Mapped["DeliveryReceiptRecord | None"] = relationship(
        back_populates="attempt", uselist=False
    )


class DeliveryReceiptRecord(Base):
    """AD-7.4 - identical shape from every adapter.

    Named ...Record to leave the plain name DeliveryReceipt free for the
    in-process dataclass the adapters return (app/domains/emergency_response/
    adapters/base.py).
    """
    __tablename__ = "delivery_receipt"

    receipt_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    attempt_id: Mapped[int] = mapped_column(
        ForeignKey("escalation_attempt.attempt_id"), nullable=False, unique=True
    )
    channel_type: Mapped[ChannelType] = mapped_column(
        Enum(ChannelType, name="channel_type", create_type=False), nullable=False
    )
    # the distinction that matters legally: never-delivered vs delivered-unacked
    delivered: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    message_id: Mapped[str | None] = mapped_column(String(200), nullable=True)
    failure_reason: Mapped[str | None] = mapped_column(String(500), nullable=True)

    attempt: Mapped["EscalationAttempt"] = relationship(back_populates="receipt")
