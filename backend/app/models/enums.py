"""Enumerations used across the ERD.

Every enum here mirrors an enum annotation in docs/erd.md. Kept in one module
so the schema and the (future) business logic can never drift apart.
"""
import enum


class UserRole(str, enum.Enum):
    """AD-1.1 - four FIXED tiers, matching the organizational hierarchy."""
    TRAFFIC_OFFICER = "traffic_officer"
    SECURITY_OFFICER = "security_officer"
    MANAGER = "manager"
    SUPER_ADMIN = "super_admin"


class LocationSensitivity(str, enum.Enum):
    SCHOOL = "school"
    NARROW_ONE_WAY = "narrow_one_way"
    NORMAL = "normal"


class ModelType(str, enum.Enum):
    YOLO_V8N = "yolo_v8n"
    CRNN_WESTERN = "crnn_western"
    CRNN_ARABIC = "crnn_arabic"
    PADDLEX_CONSULT = "paddlex_consult"
    INCIDENT_CNN = "incident_cnn"
    DEEPSORT = "deepsort"


class ThresholdModule(str, enum.Enum):
    """AD-2.7 - independently adjustable per module (opposite error-cost profiles)."""
    PLATE_READ = "plate_read"
    BLACKLIST_MATCH = "blacklist_match"
    INCIDENT_INTERNAL = "incident_internal"
    INCIDENT_MEDICAL = "incident_medical"


class PlateColor(str, enum.Enum):
    BLUE = "blue"
    RED = "red"
    LEMON_GREEN = "lemon_green"
    YELLOW = "yellow"


class VehicleType(str, enum.Enum):
    """AD-2.5 - derived from plate colour only, never from text reading."""
    PRIVATE = "private"
    TRANSPORT = "transport"
    GOVERNMENT = "government"
    TAXI = "taxi"


class SyncStatus(str, enum.Enum):
    LOCAL_QUEUED = "local_queued"
    SYNCED = "synced"


class CrossVerifyResult(str, enum.Enum):
    """AD-3.2 - English head weighted higher on disagreement."""
    AGREE = "agree"
    DISAGREE_ENGLISH_WON = "disagree_english_won"
    DISAGREE_ESCALATED = "disagree_escalated"


class DecisionPath(str, enum.Enum):
    AUTO_PASS = "auto_pass"
    PADDLEX_AGREE_PASS = "paddlex_agree_pass"
    PADDLEX_DISAGREE_PANEL = "paddlex_disagree_panel"
    PARTIAL_PADDLEX = "partial_paddlex"
    PARTIAL_SUSPECTED = "partial_suspected"
    PANEL_RESOLVED = "panel_resolved"
    PANEL_ESCALATED = "panel_escalated"


class ReadStatus(str, enum.Enum):
    """AD-2.4 - partial reads are a first-class state, never dropped."""
    FULL = "full"
    PARTIAL_PLATE_ONLY = "partial_plate_only"
    PARTIAL_GOV_ONLY = "partial_gov_only"
    FAILED = "failed"


class MatchType(str, enum.Enum):
    """AD-2.4 - suspected must be visually distinct from confirmed in the UI."""
    CONFIRMED_FULL = "confirmed_full"
    SUSPECTED_PARTIAL = "suspected_partial"


class PanelStatus(str, enum.Enum):
    """AD-3.7 - 2-of-3 resolves; 3-way disagreement escalates a tier."""
    OPEN = "open"
    RESOLVED_2OF3 = "resolved_2of3"
    ESCALATED_ALL_DISAGREE = "escalated_all_disagree"


class ViolationStatus(str, enum.Enum):
    OPEN = "open"
    ACKNOWLEDGED = "acknowledged"
    CLOSED = "closed"


class IncidentStatus(str, enum.Enum):
    ALERTING = "alerting"
    EN_ROUTE = "en_route"
    CLOSED = "closed"


class ChannelType(str, enum.Enum):
    """AD-7.3 - registry key. Business logic NEVER branches on this value."""
    INTERNAL_DASHBOARD = "internal_dashboard"
    WEB_PORTAL = "web_portal"
    SMS = "sms"
    REST_API = "rest_api"
    MOCK = "mock"


class ResponderEntityType(str, enum.Enum):
    """AD-6.1 - DATA distinction only. Never branched on in code."""
    POLICE_STATION = "police_station"
    HOSPITAL = "hospital"
    HEALTH_CENTER = "health_center"


class AckState(str, enum.Enum):
    """AD-6.3 - three acknowledgment states."""
    PENDING = "pending"
    EN_ROUTE = "en_route"
    BUSY_DECLINED = "busy_declined"
    NO_RESPONSE_TIMEOUT = "no_response_timeout"


class QueueStatus(str, enum.Enum):
    QUEUED = "queued"
    SYNCING = "syncing"
    SYNCED = "synced"
    CONFLICT = "conflict"
