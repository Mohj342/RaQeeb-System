"""End-to-end tests for JWT + Argon2id auth (AD-9.1, AD-9.2).

Runs against a real in-memory SQLite DB (real SQLAlchemy models/tables) via
real HTTP requests through the actual FastAPI app (TestClient) - no mocking
of the auth logic itself. Needs no Docker/Postgres.
"""
from app.core.security import hash_password
from app.models.enums import UserRole

from tests.conftest import TEST_PASSWORD, make_user


def _seed_officer(db):
    return make_user(db, "officer_test", UserRole.TRAFFIC_OFFICER)


def test_wrong_password_rejected(client, db):
    _seed_officer(db)
    r = client.post("/api/v1/auth/login", json={"username": "officer_test", "password": "wrong"})
    assert r.status_code == 401


def test_no_username_enumeration(client, db):
    _seed_officer(db)
    r_wrong_pw = client.post("/api/v1/auth/login", json={"username": "officer_test", "password": "wrong"})
    r_unknown_user = client.post("/api/v1/auth/login", json={"username": "nobody", "password": "x"})
    assert r_wrong_pw.status_code == r_unknown_user.status_code == 401
    assert r_wrong_pw.json() == r_unknown_user.json()


def test_login_then_me(client, db):
    _seed_officer(db)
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


def test_refresh_rotation_and_reuse_detection(client, db):
    _seed_officer(db)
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


def test_logout_revokes_refresh_token(client, db):
    _seed_officer(db)
    client.post("/api/v1/auth/login", json={"username": "officer_test", "password": TEST_PASSWORD})
    r = client.post("/api/v1/auth/logout")
    assert r.status_code == 200
    r = client.post("/api/v1/auth/refresh")
    assert r.status_code == 401


def test_password_hash_uses_argon2id():
    h = hash_password(TEST_PASSWORD)
    assert h.startswith("$argon2id$")
