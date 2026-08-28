"""Application settings.

Offline-first (AD-8.1 / AD-8.2): every default here points at local
infrastructure. No cloud endpoints, no external services.
"""
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_name: str = "RaQeeb"
    api_v1_prefix: str = "/api/v1"
    debug: bool = False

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

    @property
    def database_url(self) -> str:
        return (
            f"postgresql+psycopg2://{self.postgres_user}:{self.postgres_password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )

    @property
    def redis_url(self) -> str:
        return f"redis://{self.redis_host}:{self.redis_port}/{self.redis_db}"


settings = Settings()
