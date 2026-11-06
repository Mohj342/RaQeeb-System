"""Spec item 1.1 - the server refuses to start with an unsafe configuration."""
import pytest

from app.core.config import DEFAULT_JWT_SECRET, Settings, UnsafeConfigError, validate_startup

GOOD_KEY = "k" * 64


def make(**kw) -> Settings:
    base = dict(app_env="production", jwt_secret_key=GOOD_KEY, edge_api_key="edge", ingest_enabled=True,
                cors_origins="http://localhost:5173")
    base.update(kw)
    return Settings(**base)


def test_safe_production_config_starts():
    validate_startup(make())


def test_default_jwt_secret_refused_in_production():
    with pytest.raises(UnsafeConfigError, match="default placeholder"):
        validate_startup(make(jwt_secret_key=DEFAULT_JWT_SECRET))


def test_default_jwt_secret_refused_in_development_too():
    with pytest.raises(UnsafeConfigError):
        validate_startup(make(app_env="development", jwt_secret_key=DEFAULT_JWT_SECRET))


def test_short_jwt_secret_refused():
    with pytest.raises(UnsafeConfigError, match="at least 32"):
        validate_startup(make(jwt_secret_key="x" * 31))


def test_test_mode_exempts_jwt_checks_only():
    validate_startup(make(app_env="test", jwt_secret_key=DEFAULT_JWT_SECRET))
    with pytest.raises(UnsafeConfigError, match="EDGE_API_KEY"):
        validate_startup(make(app_env="test", edge_api_key=""))


def test_empty_edge_key_refused_when_ingest_enabled():
    with pytest.raises(UnsafeConfigError, match="EDGE_API_KEY is empty"):
        validate_startup(make(edge_api_key=""))


def test_empty_edge_key_allowed_when_ingest_disabled():
    validate_startup(make(edge_api_key="", ingest_enabled=False))


def test_wildcard_cors_refused():
    with pytest.raises(UnsafeConfigError, match="CORS"):
        validate_startup(make(cors_origins="http://localhost:5173,*"))


def test_unknown_app_env_refused():
    with pytest.raises(UnsafeConfigError, match="APP_ENV"):
        validate_startup(make(app_env="prod"))


def test_all_problems_reported_together():
    with pytest.raises(UnsafeConfigError) as e:
        validate_startup(make(jwt_secret_key="short", edge_api_key=""))
    assert "JWT_SECRET_KEY" in str(e.value) and "EDGE_API_KEY" in str(e.value)


def test_cors_origin_list_parsing():
    s = make(cors_origins=" http://a.local , http://b.local ,")
    assert s.cors_origin_list == ["http://a.local", "http://b.local"]
