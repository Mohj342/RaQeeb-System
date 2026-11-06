"""Spec item 1.4 - audit reason + IP, query filters, audited CSV export,
and the database-level append-only trigger (PostgreSQL only)."""
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core.audit import write_audit_log
from app.models.audit import AuditLog
from app.models.cameras import Camera
from app.models.enums import UserRole
from app.models.incidents import Incident, IncidentClip
from app.models.organization import Zone
from tests.conftest import USE_PG, auth_headers, login, make_user

REASON = "Reviewing incident for the traffic report"


@pytest.fixture
def admin_h(client, db):
    make_user(db, "admin", UserRole.SUPER_ADMIN)
    return auth_headers(login(client, "admin"))


def test_audit_rows_carry_ip_automatically(client, db, admin_h):
    client.get("/api/v1/audit/", headers=admin_h)  # any audited call
    make_user(db, "sec", UserRole.SECURITY_OFFICER)
    client.get("/api/v1/blacklist/", headers=auth_headers(login(client, "sec")))
    row = db.query(AuditLog).filter(AuditLog.action_type == "blacklist_view").one()
    assert row.ip_address == "testclient"


def test_audit_written_outside_a_request_has_no_ip(db):
    write_audit_log(db, None, "system_event")
    db.commit()
    assert db.query(AuditLog).one().ip_address is None


def test_filters(client, db, admin_h):
    u = make_user(db, "officer", UserRole.TRAFFIC_OFFICER)
    write_audit_log(db, u.user_id, "alpha", target_table="camera")
    write_audit_log(db, u.user_id, "beta", target_table="plate_read")
    write_audit_log(db, None, "alpha", target_table="plate_read")
    db.commit()
    get = lambda q: client.get(f"/api/v1/audit/?{q}", headers=admin_h).json()
    assert {r["action_type"] for r in get(f"user_id={u.user_id}")} == {"alpha", "beta"}
    assert len(get("action_type=alpha")) == 2
    assert len(get("action_type=alpha&target_table=plate_read")) == 1
    future = (datetime.now(timezone.utc) + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%S")
    assert get(f"since={future}") == []
    assert len(get(f"until={future}&action_type=beta")) == 1


def test_audit_query_is_super_admin_only(client, db):
    make_user(db, "man", UserRole.MANAGER)
    assert client.get("/api/v1/audit/", headers=auth_headers(login(client, "man"))).status_code == 403
    assert client.get("/api/v1/audit/export.csv?reason=checking things",
                      headers=auth_headers(login(client, "man"))).status_code == 403


def test_export_requires_reason_and_is_itself_audited(client, db, admin_h):
    write_audit_log(db, None, "alpha", decision_context={"note": "محافظة 12"})
    db.commit()
    assert client.get("/api/v1/audit/export.csv", headers=admin_h).status_code == 422
    r = client.get(f"/api/v1/audit/export.csv?reason={REASON}&action_type=alpha", headers=admin_h)
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/csv")
    body = r.content.decode("utf-8-sig")
    lines = body.strip().splitlines()
    assert lines[0].startswith("audit_id,created_at,user_id,action_type")
    assert len(lines) == 2 and "محافظة 12" in body
    exp = db.query(AuditLog).filter(AuditLog.action_type == "audit_export").one()
    assert exp.reason == REASON
    assert exp.decision_context["row_count"] == 1
    assert exp.decision_context["filters"]["action_type"] == "alpha"


def test_export_neutralises_spreadsheet_formulas(client, db, admin_h):
    write_audit_log(db, None, "=HYPERLINK(\"http://evil\")")
    db.commit()
    body = client.get(f"/api/v1/audit/export.csv?reason={REASON}", headers=admin_h).content.decode("utf-8-sig")
    # the cell starts with a quote, so a spreadsheet shows it as text
    assert "\"'=HYPERLINK" in body
    assert ",\"=HYPERLINK" not in body and ",=HYPERLINK" not in body


def _clip(db):
    z = Zone(name_ar="منطقة", region="r")
    db.add(z)
    db.flush()
    cam = Camera(zone_id=z.zone_id, latitude=15.3, longitude=44.2, stream_url="rtsp://x")
    db.add(cam)
    db.flush()
    inc = Incident(camera_id=cam.camera_id, occurred_at=datetime.now(timezone.utc),
                   motion_anomaly_score=0.9, cnn_confidence=0.9)
    db.add(inc)
    db.flush()
    clip = IncidentClip(incident_id=inc.incident_id, low_res_link="/clips/1.mp4",
                        retention_expires_at=datetime.now(timezone.utc) + timedelta(days=30))
    db.add(clip)
    db.commit()
    return inc.incident_id


def test_incident_clip_requires_reason(client, db):
    incident_id = _clip(db)
    make_user(db, "officer", UserRole.TRAFFIC_OFFICER)
    h = auth_headers(login(client, "officer"))
    assert client.get(f"/api/v1/incidents/{incident_id}/clip", headers=h).status_code == 422
    r = client.get(f"/api/v1/incidents/{incident_id}/clip?reason={REASON}", headers=h)
    assert r.status_code == 200
    row = db.query(AuditLog).filter(AuditLog.action_type == "incident_clip_open").one()
    assert row.reason == REASON and row.ip_address == "testclient"


@pytest.mark.skipif(not USE_PG, reason="the append-only trigger exists only in PostgreSQL")
def test_audit_log_rejects_update_delete_truncate(db):
    write_audit_log(db, None, "immutable_event")
    db.commit()
    for stmt in ("UPDATE audit_log SET action_type = 'tampered'",
                 "DELETE FROM audit_log",
                 "TRUNCATE audit_log"):
        with pytest.raises(DBAPIError, match="append-only"):
            db.execute(text(stmt))
        db.rollback()
    assert db.query(AuditLog).one().action_type == "immutable_event"


@pytest.mark.skipif(not USE_PG, reason="the append-only trigger exists only in PostgreSQL")
def test_orm_update_of_audit_row_is_rejected(db):
    row = write_audit_log(db, None, "immutable_event")
    db.commit()
    row.reason = "edited later"
    with pytest.raises(DBAPIError):
        db.commit()
    db.rollback()
