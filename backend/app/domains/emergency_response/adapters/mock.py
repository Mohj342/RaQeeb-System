"""MockChannel - logs instead of sending.

AD-6.9 "readiness, not connection": the full external send path is exercised
end-to-end against this adapter, so only the real receiving endpoint is
absent - not the code path to it.
"""
from app.domains.emergency_response.adapters.base import (
    AlertPayload,
    DeliveryReceipt,
    NotificationChannel,
)


class MockChannel(NotificationChannel):
    channel_type = "mock"

    def send(self, entity, payload: AlertPayload) -> DeliveryReceipt:
        raise NotImplementedError("scaffolding: mock logging not implemented yet")
