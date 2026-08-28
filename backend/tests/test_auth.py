"""End-to-end tests for JWT + Argon2id auth (AD-9.1, AD-9.2).

Runs against a real in-memory SQLite DB (real SQLAlchemy models/tables) via
real HTTP requests through the actual FastAPI app (TestClient) - no mocking
of the auth logic itself. Needs no Docker/Postgres.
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
from app.models.organization import AppUser

TEST_PASSWORD = "CorrectHorseBattery9!"


@pytest.fixture
def client():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,  # one shared connection - plain :memory: gives each session its own empty DB otherwise
    )
    TestSessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
    Base.metadata.create_all(engine)

    def override_get_db():
        db = TestSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db

    seed_db = TestSessionLocal()
    user = AppUser(
        username="officer_test",
        password_hash=hash_password(TEST_PASSWORD),
        role=UserRole.TRAFFIC_OFFICER,
        zone_id=None,
    )
    seed_db.add(user)
    seed_db.commit()
    seed_db.close()

    # base_url must be https - the refresh cookie is Secure=True by design
    # (AD-9.1); httpx correctly refuses to store/send a Secure cookie over
    # a plain http:// base_url, same as a real browser would.
    with TestClient(app, base_url="https://testserver") as c:
        yield c

    app.dependency_overrides.clear()


def test_wrong_password_rejected(client):
    r = client.post("/api/v1/auth/login", json={"username": "officer_test", "password": "wrong"})
    assert r.status_code == 401


def test_no_username_enumeration(client):
    r_wrong_pw = client.post("/api/v1/auth/login", json={"username": "officer_test", "password": "wrong"})
    r_unknown_user = client.post("/api/v1/auth/login", json={"username": "nobody", "password": "x"})
    assert r_wrong_pw.status_code == r_unknown_user.status_code == 401
    assert r_wrong_pw.json() == r_unknown_user.json()


def test_login_then_me(client):
    r = client.post("/api/v1/auth/login", json={"username": "officer_test", "password": TEST_PASSWORD})
    assert r.status_code == 200
    access_token = r.json()["access_token"]
    assert client.cookies.get("raqeeb_refresh")

    r = client.get("/api/v1/auth/me")
    assert r.status_code == 401  # no bearer header

    r = client.get("/api/v1/auth/me", headers={"Authorization": "Bearer garbage.not.a.token"})
    assert r.status_code == 401

    r = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {access_token}"})
    assert r.status_code == 200
    body = r.json()
    assert body["username"] == "officer_test"
    assert body["role"] == "traffic_officer"


def test_refresh_rotation_and_reuse_detection(client):
    client.post("/api/v1/auth/login", json={"username": "officer_test", "password": TEST_PASSWORD})
    refresh_1 = client.cookies.get("raqeeb_refresh")

    r = client.post("/api/v1/auth/refresh")
    assert r.status_code == 200
    refresh_2 = client.cookies.get("raqeeb_refresh")
    assert refresh_2 != refresh_1  # rotated

    new_access_token = r.json()["access_token"]
    r = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {new_access_token}"})
    assert r.status_code == 200

    # replay the OLD (already-rotated) refresh token - must be rejected
    client.cookies.set("raqeeb_refresh", refresh_1)
    r = client.post("/api/v1/auth/refresh")
    assert r.status_code == 401
    assert "reuse_detected" in r.text

    # family-invalidation: the CURRENTLY-VALID rotated token must now ALSO
    # be dead, because reuse detection revokes the whole family, not just
    # the replayed token
    client.cookies.set("raqeeb_refresh", refresh_2)
    r = client.post("/api/v1/auth/refresh")
    assert r.status_code == 401


def test_logout_revokes_refresh_token(client):
    client.post("/api/v1/auth/login", json={"username": "officer_test", "password": TEST_PASSWORD})
    r = client.post("/api/v1/auth/logout")
    assert r.status_code == 200
    r = client.post("/api/v1/auth/refresh")
    assert r.status_code == 401


def test_password_hash_uses_argon2id():
    h = hash_password(TEST_PASSWORD)
    assert h.startswith("$argon2id$")
