"""Data-driven adapter registry.

AD-7.3: adapter selection is a dict lookup keyed on entity.channel_type.
There is deliberately NO if/switch on entity type or channel type anywhere in
business logic - that rule is what makes "add a hospital = one table row"
(AD-6.1 / AD-7.5) actually true rather than aspirational.

Scaffolding note: adapters are registered but their send() bodies are not
implemented yet (no business logic in this step).
"""
from app.domains.emergency_response.adapters.base import NotificationChannel

_REGISTRY: dict[str, NotificationChannel] = {}


def register(adapter: NotificationChannel) -> None:
    _REGISTRY[adapter.channel_type] = adapter


def get_adapter(channel_type: str) -> NotificationChannel:
    """Resolve an adapter by its registry key.

    Raises KeyError for an unknown channel_type rather than silently falling
    back: a misconfigured entity must surface loudly, not send nowhere.
    """
    try:
        return _REGISTRY[channel_type]
    except KeyError as exc:
        raise KeyError(
            f"No notification adapter registered for channel_type={channel_type!r}. "
            f"Registered: {sorted(_REGISTRY)}"
        ) from exc


def registered_channels() -> list[str]:
    return sorted(_REGISTRY)


def load_default_adapters() -> None:
    """Register the built-in adapters. Called once at app startup."""
    from app.domains.emergency_response.adapters.internal_dashboard import (
        InternalDashboardChannel,
    )
    from app.domains.emergency_response.adapters.web_portal import WebPortalChannel
    from app.domains.emergency_response.adapters.sms import SmsChannel
    from app.domains.emergency_response.adapters.rest_api import RestApiChannel
    from app.domains.emergency_response.adapters.mock import MockChannel

    for adapter_cls in (
        InternalDashboardChannel,   # AD-7.2 - the only one ACTIVE right now
        WebPortalChannel,
        SmsChannel,
        RestApiChannel,
        MockChannel,                # AD-6.9 - external path tested end-to-end against this
    ):
        register(adapter_cls())
