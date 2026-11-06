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
    # every error now carries its own request_id; everything else must match
    a, b = r_wrong_pw.json(), r_unknown_user.json()
    a.pop("request_id"), b.pop("request_id")
    assert a == b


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


def test_concurrent_refresh_race_is_not_treated_as_reuse(client, db):
    """Real bug found via live browser testing: React 18 StrictMode (dev)
    double-invokes effects, so two /auth/me calls can race, both 401, both
    fire /auth/refresh with the SAME cookie almost simultaneously - the
    second then presents an already-just-rotated token. The same race is a
    real production scenario with two open tabs, not just a dev artifact.
    Within REUSE_GRACE_SECONDS this must succeed (harmless re-rotation),
    NOT be flagged as theft - see app/core/security.py for the trade-off.
    """
    _seed_officer(db)
    client.post("/api/v1/auth/login", json={"username": "officer_test", "password": TEST_PASSWORD})
    refresh_1 = client.cookies.get("raqeeb_refresh")

    r1 = client.post("/api/v1/auth/refresh")
    assert r1.status_code == 200

    # immediately replay the now-superseded token, exactly as the losing
    # side of a real concurrent race would - must NOT be rejected
    client.cookies.set("raqeeb_refresh", refresh_1)
    r2 = client.post("/api/v1/auth/refresh")
    assert r2.status_code == 200, f"benign race incorrectly flagged as reuse: {r2.text}"

    # the family must still be alive afterward, not revoked
    r3 = client.post("/api/v1/auth/refresh")
    assert r3.status_code == 200


def test_genuine_reuse_outside_grace_window_still_revokes_family(client, db):
    """The actual attack shape (a token replayed well after its rotation,
    not a millisecond-scale race) must still trigger full family
    revocation. The row's revoked_at is pushed back to simulate time
    passing, rather than sleeping REUSE_GRACE_SECONDS+ in a test."""
    from datetime import datetime, timedelta, timezone as tz

    from app.core.security import REUSE_GRACE_SECONDS
    from app.models.auth_tokens import RefreshToken

    _seed_officer(db)
    client.post("/api/v1/auth/login", json={"username": "officer_test", "password": TEST_PASSWORD})
    refresh_1 = client.cookies.get("raqeeb_refresh")

    r = client.post("/api/v1/auth/refresh")
    assert r.status_code == 200
    refresh_2 = client.cookies.get("raqeeb_refresh")

    # backdate refresh_1's rotation timestamp past the grace window
    import hashlib
    old_hash = hashlib.sha256(refresh_1.encode("utf-8")).hexdigest()
    row = db.query(RefreshToken).filter(RefreshToken.token_hash == old_hash).one()
    row.revoked_at = datetime.now(tz.utc) - timedelta(seconds=REUSE_GRACE_SECONDS + 5)
    db.commit()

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
