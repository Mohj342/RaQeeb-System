"""End-to-end tests of the server side of the live pipeline, through the
real app over HTTP/WebSocket (in-memory SQLite, like the other tests)."""
import pytest

from app.core.config import settings
from app.models.audit import AuditLog
from app.models.blacklist import BlacklistEntry, BlacklistMatch
from app.models.cameras import Camera
from app.models.enums import UserRole
from app.models.organization import AppUser, Governorate, Zone
from app.models.review_panel import PanelAssignment
from app.models.plate_reads import PlateRead
from tests.conftest import auth_headers, login, make_user

EDGE_KEY = "test-edge-key"


@pytest.fixture(autouse=True)
def edge_key(monkeypatch):
    monkeypatch.setattr(settings, "edge_api_key", EDGE_KEY)


@pytest.fixture
def world(db):
    zone = Zone(name_ar="منطقة اختبار", region="North")
    db.add(zone)
    db.commit()
    cam = Camera(zone_id=zone.zone_id, latitude=15.35, longitude=44.2, stream_url="http://192.168.1.5:8080/video")
    db.add(cam)
    db.add(Governorate(governorate_code=5, name_ar="رمز 5"))
    db.commit()
    db.add(BlacklistEntry(governorate_code=5, plate_number="123", reason="مطلوبة"))
    db.commit()
    return {"zone": zone, "cam": cam}


def payload(cam_id, w, wc, a, ac, ref="outputs/live/e1_frame.jpg"):
    return {
        "camera_id": cam_id, "captured_at": "2026-11-02T20:00:00+03:00", "frame_ref": ref,
        "bbox": {"x1": 10, "y1": 20, "x2": 110, "y2": 60}, "yolo_confidence": 0.93,
        "models": {"yolo": "plates_yolov8n_gpu", "crnn_western": "crnn_en_v2_full", "crnn_arabic": "crnn_ar"},
        "western": {"text": w, "confidence": wc, "char_steps": [3, 9, 15, 21]},
        "arabic": {"text": a, "confidence": ac, "char_steps": [4, 10, 16, 22]},
        "frames_voted": 6,
    }


def post(client, body, key=EDGE_KEY):
    return client.post("/api/v1/plate-reads/ingest", json=body, headers={"X-Edge-Key": key})


def test_ingest_requires_edge_key(client, world, monkeypatch):
    assert post(client, payload(world["cam"].camera_id, "5123", .99, "٥١٢٣", .99), key="wrong").status_code == 401
    monkeypatch.setattr(settings, "edge_api_key", "")
    assert post(client, payload(world["cam"].camera_id, "5123", .99, "٥١٢٣", .99)).status_code == 503


def test_confident_agreeing_read_is_confirmed_match_and_pushed(client, db, world):
    make_user(db, "sec", UserRole.SECURITY_OFFICER)
    make_user(db, "tr", UserRole.TRAFFIC_OFFICER, zone_id=world["zone"].zone_id)
    sec_tok, tr_tok = login(client, "sec"), login(client, "tr")

    with client.websocket_connect(f"/api/v1/live/ws?token={sec_tok}") as ws_sec, \
         client.websocket_connect(f"/api/v1/live/ws?token={tr_tok}") as ws_tr:
        assert ws_sec.receive_json()["type"] == "hello"
        assert ws_tr.receive_json()["type"] == "hello"

        r = post(client, payload(world["cam"].camera_id, "5123", 0.97, "٥١٢٣", 0.95))
        assert r.status_code == 200, r.text
        s = r.json()
        assert s["decision_path"] == "auto_pass" and s["read_status"] == "full"
        assert (s["governorate_code"], s["plate_number"]) == (5, "123")
        assert s["threshold_value_snapshot"] == settings.default_plate_auto_pass
        assert [m["match_type"] for m in s["matches"]] == ["confirmed_full"]

        alert = ws_sec.receive_json()
        assert alert["type"] == "blacklist_match" and alert["match_type"] == "confirmed_full"
        assert ws_sec.receive_json()["type"] == "plate_read"
        # traffic officer gets the read feed but NEVER the blacklist alert
        assert ws_tr.receive_json()["type"] == "plate_read"

    db.expire_all()
    m = db.query(BlacklistMatch).one()
    assert m.alert_sent_at is not None and m.match_latency_ms is not None
    actions = {a.action_type for a in db.query(AuditLog).all()}
    assert {"plate_read_ingest", "blacklist_match_auto"} <= actions


def test_ingest_is_idempotent_for_offline_resend(client, db, world):
    body = payload(world["cam"].camera_id, "5123", 0.97, "٥١٢٣", 0.95)
    first = post(client, body).json()
    again = post(client, body).json()
    assert again["duplicate"] is True and again["plate_read_id"] == first["plate_read_id"]
    assert db.query(PlateRead).count() == 1


def test_disagreement_creates_panel_and_two_of_three_confirms(client, db, world):
    for i in range(3):
        make_user(db, f"t{i}", UserRole.TRAFFIC_OFFICER, zone_id=world["zone"].zone_id)
    s = post(client, payload(world["cam"].camera_id, "5123", 0.99, "٥١٢٨", 0.99)).json()
    assert s["cross_verify_result"] == "disagree_escalated"
    assert [m["match_type"] for m in s["matches"]] == ["suspected_partial"]
    assert s["panel_id"] is not None

    tokens = {f"t{i}": login(client, f"t{i}") for i in range(3)}
    panel = client.get(f"/api/v1/review_panel/{s['panel_id']}", headers=auth_headers(tokens["t0"])).json()
    mine = {u: next(a for a in client.get(f"/api/v1/review_panel/{s['panel_id']}",
                                          headers=auth_headers(t)).json()["assignments"] if a["is_me"])
            for u, t in tokens.items()}
    assert len(panel["assignments"]) == 3

    r1 = client.post(f"/api/v1/review_panel/assignments/{mine['t0']['assignment_id']}/verify",
                     json={"submitted_governorate_code": 5, "submitted_plate_number": "123"},
                     headers=auth_headers(tokens["t0"]))
    assert r1.json()["panel_status"] == "open"
    r2 = client.post(f"/api/v1/review_panel/assignments/{mine['t1']['assignment_id']}/verify",
                     json={"submitted_governorate_code": 5, "submitted_plate_number": "123"},
                     headers=auth_headers(tokens["t1"]))
    assert r2.json()["panel_status"] == "resolved_2of3"
    # third reviewer can no longer change the outcome
    r3 = client.post(f"/api/v1/review_panel/assignments/{mine['t2']['assignment_id']}/verify",
                     json={"submitted_governorate_code": 5, "submitted_plate_number": "128"},
                     headers=auth_headers(tokens["t2"]))
    assert r3.status_code == 409

    db.expire_all()
    read = db.get(PlateRead, s["plate_read_id"])
    assert read.decision_path.value == "panel_resolved" and read.plate_number == "123"
    assert db.query(BlacklistMatch).one().match_type.value == "confirmed_full"  # upgraded, not duplicated


def test_three_way_disagreement_escalates(client, db, world):
    for i in range(3):
        make_user(db, f"t{i}", UserRole.TRAFFIC_OFFICER, zone_id=world["zone"].zone_id)
    s = post(client, payload(world["cam"].camera_id, "5123", 0.5, "٥١٢٣", 0.5)).json()
    tokens = {f"t{i}": login(client, f"t{i}") for i in range(3)}
    for i, plate in enumerate(["123", "124", "125"]):
        a = next(x for x in client.get(f"/api/v1/review_panel/{s['panel_id']}",
                                       headers=auth_headers(tokens[f"t{i}"])).json()["assignments"] if x["is_me"])
        r = client.post(f"/api/v1/review_panel/assignments/{a['assignment_id']}/verify",
                        json={"submitted_governorate_code": 5, "submitted_plate_number": plate},
                        headers=auth_headers(tokens[f"t{i}"]))
    assert r.json()["panel_status"] == "escalated_all_disagree"
    assert r.json()["escalated_to_tier"] == "security_officer"


def test_panel_not_faked_without_three_reviewers(client, db, world):
    s = post(client, payload(world["cam"].camera_id, "5123", 0.5, "٥١٢٣", 0.5)).json()
    assert s["panel_id"] is None
    assert db.query(AuditLog).filter(AuditLog.action_type == "review_panel_not_created").count() == 1


def test_stream_ticket_rbac_and_validation(client, db, world):
    make_user(db, "sec", UserRole.SECURITY_OFFICER)
    make_user(db, "man", UserRole.MANAGER)
    cam_id = world["cam"].camera_id
    reason = {"reason": "Tracking a reported stolen vehicle"}
    assert client.post(f"/api/v1/live/cameras/{cam_id}/ticket", json=reason,
                       headers=auth_headers(login(client, "man"))).status_code == 403
    sec = auth_headers(login(client, "sec"))
    # spec 1.4: opening a live stream needs a reason
    assert client.post(f"/api/v1/live/cameras/{cam_id}/ticket", headers=sec).status_code == 422
    assert client.post(f"/api/v1/live/cameras/{cam_id}/ticket", json={"reason": "   x   "},
                       headers=sec).status_code == 422
    t = client.post(f"/api/v1/live/cameras/{cam_id}/ticket", json=reason, headers=sec).json()
    # a ticket for camera X cannot open camera Y
    assert client.get(f"/api/v1/live/cameras/{cam_id + 1}/stream?ticket={t['ticket']}").status_code == 403
    assert client.get(f"/api/v1/live/cameras/{cam_id}/stream?ticket=garbage").status_code == 401
    rows = db.query(AuditLog).filter(AuditLog.action_type == "live_stream_open").all()
    assert len(rows) == 1
    assert rows[0].reason == reason["reason"]
    assert rows[0].ip_address == "testclient"


def test_websocket_rejects_bad_token(client):
    from starlette.websockets import WebSocketDisconnect
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/api/v1/live/ws?token=bad") as ws:
            ws.receive_json()


def test_reviewer_sees_only_own_assignment_and_its_image(client, db, world, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "evidence_root", tmp_path)
    ref = "outputs/live_runs/r1/evidence/abc_frame.jpg"
    crop = tmp_path / ref.replace("_frame.jpg", "_crop.jpg")
    crop.parent.mkdir(parents=True)
    crop.write_bytes(b"\xff\xd8\xff\xe0fakejpeg")
    for i in range(3):
        make_user(db, f"t{i}", UserRole.TRAFFIC_OFFICER, zone_id=world["zone"].zone_id)
    outsider = make_user(db, "t9", UserRole.TRAFFIC_OFFICER, zone_id=world["zone"].zone_id)
    s = post(client, payload(world["cam"].camera_id, "5123", 0.5, "٥١٢٣", 0.5, ref=ref)).json()
    assigned = {a.reviewer_id for a in db.query(PanelAssignment).filter(PanelAssignment.panel_id == s["panel_id"])}
    reviewer = next(u for u in ["t0", "t1", "t2", "t9"] if db.query(AppUser).filter_by(username=u).one().user_id in assigned)
    nonmember = next(u for u in ["t0", "t1", "t2", "t9"] if db.query(AppUser).filter_by(username=u).one().user_id not in assigned)
    tok = login(client, reviewer)
    mine = client.get("/api/v1/review_panel/mine", headers=auth_headers(tok)).json()
    assert len(mine) == 1 and mine[0]["panel_id"] == s["panel_id"]
    img = client.get(f"/api/v1/review_panel/assignments/{mine[0]['assignment_id']}/image", headers=auth_headers(tok))
    assert img.status_code == 200 and img.content.startswith(b"\xff\xd8")
    other = login(client, nonmember)
    assert client.get("/api/v1/review_panel/mine", headers=auth_headers(other)).json() == []
    assert client.get(f"/api/v1/review_panel/assignments/{mine[0]['assignment_id']}/image",
                      headers=auth_headers(other)).status_code == 404
