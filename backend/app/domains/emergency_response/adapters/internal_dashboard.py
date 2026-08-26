"""InternalDashboardChannel - WebSocket push to the operator dashboard.

AD-7.2: the ONLY adapter active right now. Scaffolding - send() is not
implemented yet (no business logic in this step).
"""
from app.domains.emergency_response.adapters.base import (
    AlertPayload,
    DeliveryReceipt,
    NotificationChannel,
)


class InternalDashboardChannel(NotificationChannel):
    channel_type = "internal_dashboard"

    def send(self, entity, payload: AlertPayload) -> DeliveryReceipt:
        raise NotImplementedError("scaffolding: WebSocket push not implemented yet")
