"""Shared test fixtures - one in-memory SQLite DB + FastAPI TestClient per
test, real HTTP requests through the real app, no mocking of app logic.
"""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base, get_db
from app.core.security import hash_password
from app.main import app
from app.models.enums import UserRole
from app.models.organization import AppUser, Zone

TEST_PASSWORD = "CorrectHorseBattery9!"


@pytest.fixture
def db_session_factory():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
    Base.metadata.create_all(engine)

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


def login(client: TestClient, username: str) -> str:
    r = client.post("/api/v1/auth/login", json={"username": username, "password": TEST_PASSWORD})
    assert r.status_code == 200, f"login failed for {username}: {r.text}"
    return r.json()["access_token"]


def auth_headers(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}
