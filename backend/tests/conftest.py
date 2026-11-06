"""Shared test fixtures - real HTTP requests through the real app, no
mocking of app logic.

Two database modes:
  - default: one in-memory SQLite DB per test (fast, no Docker needed),
    schema from the ORM metadata.
  - RAQEEB_TEST_PG=1: the real PostgreSQL database `raqeeb_test` (never
    the working `raqeeb` DB). The schema is built by running the Alembic
    migrations once per session - so the suite also proves the migrations
    match the models - and every table is truncated before each test.

    cd backend
    $env:RAQEEB_TEST_PG = "1"; ..\\venv_backend\\Scripts\\python -m pytest -q
"""
import os

# Hermetic settings, fixed BEFORE the app is imported: environment
# variables take precedence over backend/.env, so the developer's local
# secrets never leak into, or break, a test run.
os.environ["APP_ENV"] = "test"
os.environ["JWT_SECRET_KEY"] = "test-only-secret-key-that-is-at-least-32-chars"
os.environ["EDGE_API_KEY"] = "test-edge-key"
os.environ["INGEST_ENABLED"] = "true"
os.environ["CORS_ORIGINS"] = "http://localhost:5173"
USE_PG = os.environ.get("RAQEEB_TEST_PG") == "1"
if USE_PG:
    os.environ["POSTGRES_DB"] = "raqeeb_test"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from app.core.config import settings  # noqa: E402
from app.core.database import Base, get_db  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.main import app  # noqa: E402
from app.models.enums import UserRole  # noqa: E402
from app.models.organization import AppUser, Zone  # noqa: E402,F401

TEST_PASSWORD = "CorrectHorseBattery9!"

assert not USE_PG or settings.postgres_db == "raqeeb_test", "refusing to run tests against a non-test database"


@pytest.fixture(scope="session")
def pg_engine():
    """Migrated raqeeb_test engine (PG mode only)."""
    from alembic import command
    from alembic.config import Config

    cfg = Config(os.path.join(os.path.dirname(os.path.dirname(__file__)), "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(os.path.dirname(os.path.dirname(__file__)), "alembic"))
    command.upgrade(cfg, "head")
    engine = create_engine(settings.database_url, future=True)
    yield engine
    engine.dispose()


def _truncate_all(engine) -> None:
    tables = ", ".join(f'"{t.name}"' for t in Base.metadata.sorted_tables)
    with engine.begin() as conn:
        # replica mode skips user triggers for this session only, so the
        # append-only trigger on audit_log does not block test cleanup
        conn.execute(text("SET session_replication_role = replica"))
        conn.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
        conn.execute(text("SET session_replication_role = DEFAULT"))


@pytest.fixture
def db_session_factory(request):
    if USE_PG:
        engine = request.getfixturevalue("pg_engine")
        _truncate_all(engine)
    else:
        engine = create_engine(
            "sqlite:///:memory:",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)

    def override_get_db():
        db = SessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    yield SessionLocal
    app.dependency_overrides.clear()


@pytest.fixture
def client(db_session_factory):
    # base_url MUST be https - refresh cookie is Secure=True by design (AD-9.1)
    with TestClient(app, base_url="https://testserver") as c:
        yield c


@pytest.fixture
def db(db_session_factory):
    """A raw session for direct seeding, separate from the app's own."""
    session = db_session_factory()
    yield session
    session.close()


def make_user(db, username: str, role: UserRole, zone_id: int | None = None) -> AppUser:
    user = AppUser(username=username, password_hash=hash_password(TEST_PASSWORD), role=role, zone_id=zone_id)
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def login(client: TestClient, username: str, password: str = TEST_PASSWORD) -> str:
    r = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, f"login failed for {username}: {r.text}"
    return r.json()["access_token"]


def auth_headers(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}
