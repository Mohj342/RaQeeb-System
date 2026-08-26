"""WebPortalChannel - ready but not activated (AD-7.2)."""
from app.domains.emergency_response.adapters.base import (
    AlertPayload,
    DeliveryReceipt,
    NotificationChannel,
)


class WebPortalChannel(NotificationChannel):
    channel_type = "web_portal"

    def send(self, entity, payload: AlertPayload) -> DeliveryReceipt:
        raise NotImplementedError("scaffolding: web portal delivery not implemented yet")
