"""Application settings.

Offline-first (AD-8.1 / AD-8.2): every default here points at local
infrastructure. No cloud endpoints, no external services.
"""
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

# project root (backend/app/core/config.py -> RaQeeb-System/)
_PROJECT_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_name: str = "RaQeeb"
    api_v1_prefix: str = "/api/v1"
    debug: bool = False
    # production | development | test. Defaults to the strictest mode so a
    # missing setting can never silently relax the startup checks below.
    app_env: str = "production"

    # PostgreSQL (local)
    postgres_user: str = "raqeeb"
    postgres_password: str = "raqeeb_dev_password"
    postgres_host: str = "localhost"
    postgres_port: int = 5432
    postgres_db: str = "raqeeb"

    # Redis (local) - hot cache for the <50ms blacklist composite lookup (AD-2.3)
    redis_host: str = "localhost"
    redis_port: int = 6379
    redis_db: int = 0

    # JWT (AD-1.1, AD-9.1) - short-lived access token + rotating/revocable refresh token
    jwt_secret_key: str = "CHANGE_ME_IN_PRODUCTION"
    jwt_algorithm: str = "HS256"
    jwt_access_expire_minutes: int = 15
    jwt_refresh_expire_days: int = 30

    # Edge -> server link (live pipeline). The edge node (camera-side
    # inference process) authenticates with this shared key in the
    # X-Edge-Key header. Empty = ingest disabled (refuses with 503), so a
    # forgotten setting can never leave the endpoint open.
    edge_api_key: str = ""
    # Edge ingest switch. When true, an empty EDGE_API_KEY is a startup error
    # (see validate_startup) instead of a silent 503 at request time.
    ingest_enabled: bool = True
    # Where the edge node serves its annotated MJPEG stream (local only,
    # AD-8.2). The server proxies it to the dashboard behind RBAC + audit.
    edge_stream_base: str = "http://127.0.0.1:8090"
    # Lifetime of a one-camera stream ticket (an <img> tag cannot send an
    # Authorization header, so the dashboard exchanges its JWT for this).
    stream_ticket_seconds: int = 60

    # Plate-read decision defaults, used ONLY when no active threshold_config
    # row exists for module plate_read (the value used is still snapshotted
    # on every read - AD-2.6).
    default_plate_auto_pass: float = 0.90
    default_plate_gray_low: float = 0.70
    # Tier whose members sit on the 3-person panel for uncertain reads (AD-3.5)
    review_panel_tier: str = "traffic_officer"
    # A panel reviewer who has not answered within this many minutes is
    # replaced by another reviewer of the same tier (spec 3.2). The check
    # runs in the background every panel_check_interval_seconds
    # (0 = background check disabled; the function can still be called).
    panel_response_timeout_minutes: int = 60
    panel_check_interval_seconds: int = 60
    # Root that frame_ref / crop paths from the edge node are relative to
    # (both run on the same local machine in the prototype)
    evidence_root: Path = _PROJECT_ROOT

    # CORS - comma-separated list of allowed browser origins. Never "*":
    # the refresh cookie is credentialed, and a wildcard would let any site
    # drive the API with the user's session.
    cors_origins: str = "http://localhost:5173"

    # Login throttling (per username and per client IP). A username or IP
    # with at least N failed attempts inside the window is locked for
    # login_lockout_minutes after its latest failure.
    login_window_minutes: int = 15
    login_max_failures_per_user: int = 5
    login_max_failures_per_ip: int = 20
    login_lockout_minutes: int = 15

    # Password policy, applied when a password is set (create / change /
    # reset), never retroactively to existing hashes.
    password_min_length: int = 12
    password_min_classes: int = 3  # of: lower, upper, digit, symbol

    # Request size limits (bytes). Ingest carries one tracked plate as JSON,
    # so it gets a much tighter cap than the general limit.
    max_body_bytes: int = 1_048_576
    max_ingest_body_bytes: int = 262_144

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def database_url(self) -> str:
        return (
            f"postgresql+psycopg2://{self.postgres_user}:{self.postgres_password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )

    @property
    def redis_url(self) -> str:
        return f"redis://{self.redis_host}:{self.redis_port}/{self.redis_db}"


DEFAULT_JWT_SECRET = "CHANGE_ME_IN_PRODUCTION"
MIN_JWT_SECRET_LENGTH = 32


class UnsafeConfigError(RuntimeError):
    """Raised at startup when the configuration is unsafe to serve with."""


def validate_startup(s: "Settings") -> None:
    """Refuse to start with a configuration that would be insecure.

    Called from the application lifespan, so `uvicorn app.main:app` exits
    before accepting a single request. Test mode is the only exemption for
    the JWT checks (fixtures need a predictable key).
    """
    problems: list[str] = []
    if s.app_env not in ("production", "development", "test"):
        problems.append(f"APP_ENV must be production, development or test (got {s.app_env!r})")
    if s.app_env != "test":
        if s.jwt_secret_key == DEFAULT_JWT_SECRET:
            problems.append("JWT_SECRET_KEY is still the default placeholder")
        elif len(s.jwt_secret_key) < MIN_JWT_SECRET_LENGTH:
            problems.append(f"JWT_SECRET_KEY must be at least {MIN_JWT_SECRET_LENGTH} characters")
    if s.ingest_enabled and not s.edge_api_key:
        problems.append("INGEST_ENABLED is true but EDGE_API_KEY is empty")
    if "*" in s.cors_origin_list:
        problems.append("CORS_ORIGINS must list explicit origins, never '*'")
    if problems:
        raise UnsafeConfigError("Refusing to start: " + "; ".join(problems))


settings = Settings()
