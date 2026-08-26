"""SmsChannel - ready but not activated (AD-7.2)."""
from app.domains.emergency_response.adapters.base import (
    AlertPayload,
    DeliveryReceipt,
    NotificationChannel,
)


class SmsChannel(NotificationChannel):
    channel_type = "sms"

    def send(self, entity, payload: AlertPayload) -> DeliveryReceipt:
        raise NotImplementedError("scaffolding: SMS delivery not implemented yet")
