"""RestApiChannel - POSTs to an external responder endpoint (AD-6.9).

Target contract: POST /api/v1/incident-alert with a per-entity auth key.
Acceptance standard: integrating a real hospital is "enter data + hand over
an API key", with zero code changed.
"""
from app.domains.emergency_response.adapters.base import (
    AlertPayload,
    DeliveryReceipt,
    NotificationChannel,
)


class RestApiChannel(NotificationChannel):
    channel_type = "rest_api"

    def send(self, entity, payload: AlertPayload) -> DeliveryReceipt:
        raise NotImplementedError("scaffolding: REST POST not implemented yet")
