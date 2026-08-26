"""Adapter contract for outbound notification channels.

AD-7.1: the core calls exactly one method - send(entity, payload) - and never
learns which channel or which receiver is behind it.

AD-7.4: every adapter returns the identical DeliveryReceipt shape, so the
escalation logic works the same regardless of channel. `delivered` is what
distinguishes "never delivered" from "delivered but unacknowledged" (AD-6.4).
"""
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime


@dataclass
class AlertPayload:
    """What every channel receives. Channel-agnostic by construction."""
    incident_id: int
    occurred_at: datetime
    camera_id: int
    latitude: float
    longitude: float
    clip_link: str | None = None
    involved_plates: list[str] = field(default_factory=list)
    note: str | None = None


@dataclass
class DeliveryReceipt:
    """Uniform result from every adapter (AD-7.4)."""
    channel_type: str
    delivered: bool
    delivered_at: datetime | None = None
    message_id: str | None = None
    failure_reason: str | None = None


class NotificationChannel(ABC):
    """Single abstract interface. Implementations live beside this file."""

    channel_type: str

    @abstractmethod
    def send(self, entity, payload: AlertPayload) -> DeliveryReceipt:
        """Deliver `payload` to `entity`, returning a uniform receipt.

        Implementations must not raise on delivery failure - they report it
        via DeliveryReceipt(delivered=False, failure_reason=...) so the
        escalation timer logic stays identical across channels.
        """
        raise NotImplementedError
