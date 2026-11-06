"""All ORM models.

Imported here so Alembic's autogenerate sees every table via Base.metadata.
"""
from app.core.database import Base  # noqa: F401

from app.models.organization import Zone, Governorate, AppUser  # noqa: F401
from app.models.auth_tokens import LoginAttempt, RefreshToken  # noqa: F401
from app.models.cameras import Camera, ModelVersion, ThresholdConfig  # noqa: F401
from app.models.detections import Detection  # noqa: F401
from app.models.plate_reads import PlateRead  # noqa: F401
from app.models.blacklist import BlacklistEntry, BlacklistMatch  # noqa: F401
from app.models.review_panel import (  # noqa: F401
    ReviewPanel,
    PanelAssignment,
    ReviewerVerification,
)
from app.models.violations import SeverityWeightConfig, Violation  # noqa: F401
from app.models.incidents import (  # noqa: F401
    Incident,
    IncidentClip,
    IncidentVehicle,
    IncidentAck,
)
from app.models.emergency_response import (  # noqa: F401
    NotificationChannelConfig,
    ResponderEntity,
    EscalationAttempt,
    DeliveryReceiptRecord,
)
from app.models.audit import AuditLog  # noqa: F401
from app.models.sync import SyncQueue  # noqa: F401

__all__ = [
    "Base",
    "Zone", "Governorate", "AppUser", "RefreshToken", "LoginAttempt",
    "Camera", "ModelVersion", "ThresholdConfig",
    "Detection", "PlateRead",
    "BlacklistEntry", "BlacklistMatch",
    "ReviewPanel", "PanelAssignment", "ReviewerVerification",
    "SeverityWeightConfig", "Violation",
    "Incident", "IncidentClip", "IncidentVehicle", "IncidentAck",
    "NotificationChannelConfig", "ResponderEntity", "EscalationAttempt", "DeliveryReceiptRecord",
    "AuditLog", "SyncQueue",
]
