"""Spec item 1.3 - security headers, request id, body limits, error shape,
pagination, CORS, /health and /metrics."""
import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.main import app
from app.models.enums import UserRole
from tests.conftest import auth_headers, login, make_user


def test_security_headers_on_every_response(client):
    for r in (client.get("/health"), client.get("/api/v1/does-not-exist")):
        assert r.headers["x-content-type-options"] == "nosniff"
        assert r.headers["x-frame-options"] == "DENY"
        assert r.headers["referrer-policy"] == "no-referrer"
        assert "default-src 'none'" in r.headers["content-security-policy"]
        assert len(r.headers["x-request-id"]) >= 8


def test_docs_get_a_csp_that_lets_them_render(client):
    r = client.get("/docs")
    assert "cdn.jsdelivr.net" in r.headers["content-security-policy"]


def test_request_id_echoed_when_sane_and_replaced_when_not(client):
    assert client.get("/health", headers={"X-Request-ID": "abcDEF-1234_x"}).headers["x-request-id"] == "abcDEF-1234_x"
    r = client.get("/health", headers={"X-Request-ID": "bad id with spaces\n"})
    assert r.headers["x-request-id"] != "bad id with spaces\n"


def test_error_shape_is_uniform(client):
    r = client.get("/api/v1/does-not-exist")
    body = r.json()
    assert r.status_code == 404
    assert set(body) == {"detail", "code", "request_id"}
    assert body["code"] == "not_found"
    assert body["request_id"] == r.headers["x-request-id"]


def test_401_has_uniform_shape(client):
    body = client.get("/api/v1/auth/me").json()
    assert body["code"] == "unauthorized" and "request_id" in body


def test_validation_error_never_echoes_submitted_values(client):
    r = client.post("/api/v1/auth/login", json={"username": "u", "password": {"secret": "hunter2-value"}})
    assert r.status_code == 422
    assert r.json()["code"] == "validation_error"
    assert "hunter2-value" not in r.text


def test_unexpected_exception_is_generic_500_without_internals(db_session_factory):
    def boom():
        raise RuntimeError("database password is P@ss-internal")

    app.add_api_route("/__test_boom", boom)
    try:
        with TestClient(app, base_url="https://testserver", raise_server_exceptions=False) as c:
            r = c.get("/__test_boom")
        assert r.status_code == 500
        assert r.json()["code"] == "internal_error"
        assert "P@ss-internal" not in r.text and "RuntimeError" not in r.text
        assert r.headers["x-content-type-options"] == "nosniff"
        assert r.json()["request_id"] == r.headers["x-request-id"]
    finally:
        app.router.routes[:] = [rt for rt in app.router.routes if getattr(rt, "path", None) != "/__test_boom"]


def test_ingest_body_over_limit_is_413(client):
    big = b"{" + b" " * (settings.max_ingest_body_bytes + 10) + b"}"
    r = client.post("/api/v1/plate-reads/ingest", content=big,
                    headers={"Content-Type": "application/json", "X-Edge-Key": "test-edge-key"})
    assert r.status_code == 413
    assert r.json()["code"] == "payload_too_large"


def test_chunked_body_over_limit_is_413_even_without_content_length(client):
    def gen():
        for _ in range(40):
            yield b" " * 10_000  # 400 KB > 256 KB ingest limit
    r = client.post("/api/v1/plate-reads/ingest", content=gen(),
                    headers={"Content-Type": "application/json", "X-Edge-Key": "test-edge-key"})
    assert r.status_code == 413


def test_general_limit_applies_elsewhere(client):
    big = b"x" * (settings.max_body_bytes + 1)
    r = client.post("/api/v1/auth/login", content=big, headers={"Content-Type": "application/json"})
    assert r.status_code == 413


def test_pagination_bounds(client, db):
    make_user(db, "admin", UserRole.SUPER_ADMIN)
    h = auth_headers(login(client, "admin"))
    assert client.get("/api/v1/audit/?limit=201", headers=h).status_code == 422
    assert client.get("/api/v1/audit/?limit=0", headers=h).status_code == 422
    assert client.get("/api/v1/audit/?offset=-1", headers=h).status_code == 422
    assert client.get("/api/v1/plate-reads/recent?limit=200", headers=h).status_code == 200


def test_pagination_limit_and_offset_slice(client, db):
    admin = make_user(db, "admin", UserRole.SUPER_ADMIN)
    from app.core.audit import write_audit_log
    for i in range(5):
        write_audit_log(db, admin.user_id, f"evt_{i}")
    db.commit()
    h = auth_headers(login(client, "admin"))
    all_rows = client.get("/api/v1/audit/?limit=200", headers=h).json()
    page = client.get("/api/v1/audit/?limit=2&offset=1", headers=h).json()
    assert [r["audit_id"] for r in page] == [r["audit_id"] for r in all_rows[1:3]]


def test_cors_allows_only_configured_origin(client):
    pre = {"Access-Control-Request-Method": "POST"}
    ok = client.options("/api/v1/auth/login", headers={"Origin": "http://localhost:5173", **pre})
    assert ok.headers.get("access-control-allow-origin") == "http://localhost:5173"
    assert ok.headers.get("access-control-allow-credentials") == "true"
    bad = client.options("/api/v1/auth/login", headers={"Origin": "http://evil.example", **pre})
    assert "access-control-allow-origin" not in bad.headers


def test_health_reports_db_and_websockets(client):
    body = client.get("/health").json()
    assert body["status"] == "ok"
    assert body["database"] == "ok"
    assert body["websocket_connections"] == 0
    assert body["edge"] == "unknown"


def test_metrics_super_admin_only(client, db):
    make_user(db, "admin", UserRole.SUPER_ADMIN)
    make_user(db, "man", UserRole.MANAGER)
    assert client.get("/metrics").status_code == 401
    assert client.get("/metrics", headers=auth_headers(login(client, "man"))).status_code == 403
    body = client.get("/metrics", headers=auth_headers(login(client, "admin"))).json()
    for key in ("plate_reads_last_hour", "decision_path_distribution", "blacklist_match_latency_ms_avg", "queues"):
        assert key in body
    assert body["queues"] == {"open_review_panels": 0, "sync_queue_pending": 0}


def test_access_log_never_contains_query_string(client):
    import json
    import logging

    records = []

    class Grab(logging.Handler):
        def emit(self, record):
            records.append(record.getMessage())

    logger = logging.getLogger("raqeeb.access")
    h = Grab()
    logger.addHandler(h)
    try:
        client.get("/health?token=SECRET-TOKEN-VALUE", headers={"X-Request-ID": "logtest-0001"})
    finally:
        logger.removeHandler(h)
    line = next(json.loads(m) for m in records if "logtest-0001" in m)
    assert line["path"] == "/health" and line["status"] == 200 and line["method"] == "GET"
    assert all("SECRET-TOKEN-VALUE" not in m for m in records)
