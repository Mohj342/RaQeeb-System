"""Spec item 1.2 - login throttling, password policy, password change and
reset (both revoke every refresh token), failed logins audited."""
import pytest

from app.core.config import settings
from app.core.password_policy import password_problems
from app.models.audit import AuditLog
from app.models.auth_tokens import RefreshToken
from app.models.enums import UserRole
from tests.conftest import TEST_PASSWORD, auth_headers, login, make_user

STRONG = "Ammar-Dhamar-2026!"


def _login(client, username, password):
    return client.post("/api/v1/auth/login", json={"username": username, "password": password})


# ---------------- throttling ----------------

def test_lockout_after_max_failures_even_with_correct_password(client, db):
    make_user(db, "officer", UserRole.TRAFFIC_OFFICER)
    for _ in range(settings.login_max_failures_per_user):
        assert _login(client, "officer", "wrong").status_code == 401
    r = _login(client, "officer", TEST_PASSWORD)
    assert r.status_code == 429
    assert r.json()["code"] == "too_many_requests"
    assert int(r.headers["retry-after"]) > 0
    assert db.query(AuditLog).filter(AuditLog.action_type == "login_locked").count() == 1


def test_lockout_applies_to_unknown_usernames_too(client):
    for _ in range(settings.login_max_failures_per_user):
        _login(client, "ghost", "wrong")
    assert _login(client, "ghost", "wrong").status_code == 429


def test_retrying_while_locked_does_not_count_as_new_failures(client, db):
    from app.models.auth_tokens import LoginAttempt
    make_user(db, "officer", UserRole.TRAFFIC_OFFICER)
    for _ in range(settings.login_max_failures_per_user):
        _login(client, "officer", "wrong")
    for _ in range(3):
        assert _login(client, "officer", "wrong").status_code == 429
    outcomes = [a.outcome for a in db.query(LoginAttempt).order_by(LoginAttempt.attempt_id)]
    assert outcomes.count("failure") == settings.login_max_failures_per_user
    assert outcomes.count("locked") == 3


def test_success_resets_the_username_counter(client, db):
    make_user(db, "officer", UserRole.TRAFFIC_OFFICER)
    for _ in range(settings.login_max_failures_per_user - 1):
        _login(client, "officer", "wrong")
    assert _login(client, "officer", TEST_PASSWORD).status_code == 200
    for _ in range(settings.login_max_failures_per_user - 1):
        _login(client, "officer", "wrong")
    assert _login(client, "officer", TEST_PASSWORD).status_code == 200


def test_ip_lockout_across_usernames(client, db, monkeypatch):
    monkeypatch.setattr(settings, "login_max_failures_per_ip", 4)
    make_user(db, "victim", UserRole.TRAFFIC_OFFICER)
    for name in ("a1", "a2", "a3", "a4"):
        _login(client, name, "wrong")
    # a different, valid username from the same IP is now refused
    assert _login(client, "victim", TEST_PASSWORD).status_code == 429


def test_lockout_expires(client, db, monkeypatch):
    from datetime import datetime, timedelta, timezone
    from app.models.auth_tokens import LoginAttempt
    make_user(db, "officer", UserRole.TRAFFIC_OFFICER)
    for _ in range(settings.login_max_failures_per_user):
        _login(client, "officer", "wrong")
    assert _login(client, "officer", TEST_PASSWORD).status_code == 429
    # age every attempt beyond the window + lockout
    old = datetime.now(timezone.utc) - timedelta(minutes=settings.login_lockout_minutes + settings.login_window_minutes + 1)
    for a in db.query(LoginAttempt):
        a.attempted_at = old
    db.commit()
    assert _login(client, "officer", TEST_PASSWORD).status_code == 200


def test_failed_login_is_audited_with_ip_and_no_password(client, db):
    u = make_user(db, "officer", UserRole.TRAFFIC_OFFICER)
    _login(client, "officer", "MyWrongGuess")
    _login(client, "nobody", "x")
    rows = db.query(AuditLog).filter(AuditLog.action_type == "login_failed").order_by(AuditLog.audit_id).all()
    assert len(rows) == 2
    assert rows[0].user_id == u.user_id and rows[0].target_id == u.user_id
    assert rows[1].user_id is None and rows[1].decision_context["username"] == "nobody"
    assert all(r.ip_address == "testclient" for r in rows)
    assert all("MyWrongGuess" not in str(r.decision_context) for r in rows)


def test_unknown_user_still_pays_the_password_hash_cost(client, monkeypatch):
    import app.domains.auth.router as auth_router
    calls = []
    monkeypatch.setattr(auth_router, "burn_password_check", lambda p: calls.append(p))
    _login(client, "nobody", "x")
    assert calls == ["x"]


# ---------------- password policy ----------------

@pytest.mark.parametrize("pw,ok", [
    (STRONG, True),
    ("short1!A", False),                 # too short
    ("alllowercaseletters", False),      # one class only
    ("lowercase-and-symbols", False),    # two classes
    ("Lowercase-and-symbols", True),     # three classes
    ("x" * 129 + "A1!", False),          # too long
])
def test_password_policy_rules(pw, ok):
    assert (password_problems(pw) == []) is ok


def test_password_must_not_contain_username():
    assert "must not contain the username" in password_problems("Officer7-Strong!", "officer7")


def test_user_create_enforces_policy(client, db):
    make_user(db, "admin", UserRole.SUPER_ADMIN)
    h = auth_headers(login(client, "admin"))
    weak = client.post("/api/v1/auth/users", json={"username": "newbie", "password": "weak", "role": "traffic_officer"},
                       headers=h)
    assert weak.status_code == 422 and "policy" in weak.json()["detail"]
    ok = client.post("/api/v1/auth/users", json={"username": "newbie", "password": STRONG, "role": "traffic_officer"},
                     headers=h)
    assert ok.status_code == 201


# ---------------- change / reset ----------------

def _live_tokens(db, user_id):
    db.expire_all()
    return db.query(RefreshToken).filter(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None)).count()


def test_change_password_revokes_all_sessions(client, db):
    u = make_user(db, "officer", UserRole.TRAFFIC_OFFICER)
    token = login(client, "officer")
    login(client, "officer")  # second session (another device)
    assert _live_tokens(db, u.user_id) == 2

    h = auth_headers(token)
    bad = client.post("/api/v1/auth/change-password", json={"current_password": "nope", "new_password": STRONG}, headers=h)
    assert bad.status_code == 403
    weak = client.post("/api/v1/auth/change-password",
                       json={"current_password": TEST_PASSWORD, "new_password": "weakpass"}, headers=h)
    assert weak.status_code == 422
    same = client.post("/api/v1/auth/change-password",
                       json={"current_password": TEST_PASSWORD, "new_password": TEST_PASSWORD}, headers=h)
    assert same.status_code == 422

    r = client.post("/api/v1/auth/change-password",
                    json={"current_password": TEST_PASSWORD, "new_password": STRONG}, headers=h)
    assert r.status_code == 200 and r.json()["relogin_required"] is True
    assert _live_tokens(db, u.user_id) == 0
    assert _login(client, "officer", TEST_PASSWORD).status_code == 401
    assert _login(client, "officer", STRONG).status_code == 200
    actions = {a.action_type for a in db.query(AuditLog)}
    assert {"password_change", "password_change_failed"} <= actions


def test_refresh_after_password_change_is_rejected(client, db):
    make_user(db, "officer", UserRole.TRAFFIC_OFFICER)
    token = login(client, "officer")
    old_cookie = client.cookies.get("raqeeb_refresh")
    client.post("/api/v1/auth/change-password",
                json={"current_password": TEST_PASSWORD, "new_password": STRONG}, headers=auth_headers(token))
    client.cookies.set("raqeeb_refresh", old_cookie, path="/api/v1/auth")
    assert client.post("/api/v1/auth/refresh").status_code == 401


def test_admin_reset_requires_role_and_reason_and_revokes(client, db):
    make_user(db, "admin", UserRole.SUPER_ADMIN)
    make_user(db, "man", UserRole.MANAGER)
    target = make_user(db, "officer", UserRole.TRAFFIC_OFFICER)
    login(client, "officer")
    assert _live_tokens(db, target.user_id) == 1

    url = f"/api/v1/auth/users/{target.user_id}/reset-password"
    assert client.post(url, json={"new_password": STRONG, "reason": "forgot password"},
                       headers=auth_headers(login(client, "man"))).status_code == 403
    h = auth_headers(login(client, "admin"))
    assert client.post(url, json={"new_password": STRONG}, headers=h).status_code == 422
    assert client.post(url, json={"new_password": "weak", "reason": "forgot password"}, headers=h).status_code == 422
    assert client.post("/api/v1/auth/users/99999/reset-password",
                       json={"new_password": STRONG, "reason": "forgot password"}, headers=h).status_code == 404

    r = client.post(url, json={"new_password": STRONG, "reason": "Officer forgot password, ticket 17"}, headers=h)
    assert r.status_code == 200 and r.json()["refresh_tokens_revoked"] == 1
    assert _live_tokens(db, target.user_id) == 0
    row = db.query(AuditLog).filter(AuditLog.action_type == "password_reset").one()
    assert row.reason == "Officer forgot password, ticket 17" and row.target_id == target.user_id
    assert _login(client, "officer", STRONG).status_code == 200
