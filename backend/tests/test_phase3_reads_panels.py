"""Phase 3 - reads querying, plate search, panel escalation chain, reviewer
timeout replacement, golden export, threshold scheduling, model versions
(spec items 3.1 - 3.3)."""
from datetime import datetime, timedelta, timezone

import pytest

from app.core.config import settings
from app.models.audit import AuditLog
from app.models.cameras import Camera, ThresholdConfig
from app.models.enums import PanelStatus, ThresholdModule, UserRole
from app.models.organization import Zone
from app.models.review_panel import PanelAssignment, ReviewPanel, ReviewerVerification
from tests.conftest import auth_headers, login, make_user
from tests.test_live_pipeline import payload, post

API = "/api/v1"
REASON = "Case investigation, stolen vehicle report"


@pytest.fixture
def world(db):
    z1 = Zone(name_ar="منطقة 1", region="North")
    z2 = Zone(name_ar="منطقة 2", region="North")
    db.add_all([z1, z2])
    db.commit()
    c1 = Camera(zone_id=z1.zone_id, latitude=15, longitude=44, stream_url="http://10.0.0.1/video")
    c2 = Camera(zone_id=z2.zone_id, latitude=15, longitude=44, stream_url="http://10.0.0.2/video")
    db.add_all([c1, c2])
    db.commit()
    return {"z1": z1, "z2": z2, "c1": c1, "c2": c2}


def _audit(db, action):
    db.expire_all()
    return db.query(AuditLog).filter(AuditLog.action_type == action).all()


def _ingest(client, cam_id, w="5123", a="٥١٢٣", wc=0.97, ac=0.95, ref=None):
    ref = ref or f"outputs/x/{cam_id}_{w}_{a}_{wc}_frame.jpg"
    r = post(client, payload(cam_id, w, wc, a, ac, ref=ref))
    assert r.status_code == 200, r.text
    return r.json()


# ================================ 3.1 reads ================================

def test_list_filters_and_traffic_zone_scope(client, db, world):
    make_user(db, "admin", UserRole.SUPER_ADMIN)
    make_user(db, "tr1", UserRole.TRAFFIC_OFFICER, zone_id=world["z1"].zone_id)
    make_user(db, "tr_nozone", UserRole.TRAFFIC_OFFICER)
    a = _ingest(client, world["c1"].camera_id)
    b = _ingest(client, world["c2"].camera_id, w="7777", a="٧٧٧٧")
    admin = auth_headers(login(client, "admin"))
    assert {r["plate_read_id"] for r in client.get(f"{API}/plate-reads/", headers=admin).json()} == \
        {a["plate_read_id"], b["plate_read_id"]}
    only_c2 = client.get(f"{API}/plate-reads/?camera_id={world['c2'].camera_id}", headers=admin).json()
    assert [r["plate_read_id"] for r in only_c2] == [b["plate_read_id"]]
    assert len(client.get(f"{API}/plate-reads/?decision_path=auto_pass", headers=admin).json()) == 2
    assert client.get(f"{API}/plate-reads/?read_status=failed", headers=admin).json() == []

    tr = auth_headers(login(client, "tr1"))
    assert [r["plate_read_id"] for r in client.get(f"{API}/plate-reads/", headers=tr).json()] == [a["plate_read_id"]]
    # another zone's read looks like it does not exist
    assert client.get(f"{API}/plate-reads/{b['plate_read_id']}", headers=tr).status_code == 404
    assert client.get(f"{API}/plate-reads/{a['plate_read_id']}", headers=tr).status_code == 200
    # a traffic officer with no zone sees nothing (was: everything)
    nz = auth_headers(login(client, "tr_nozone"))
    assert client.get(f"{API}/plate-reads/", headers=nz).json() == []
    assert client.get(f"{API}/plate-reads/recent", headers=nz).json() == []
    assert client.get(f"{API}/detections/", headers=nz).json() == []


def test_detail_and_evidence_served_through_server(client, db, world, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "evidence_root", tmp_path)
    (tmp_path / "outputs" / "x").mkdir(parents=True)
    (tmp_path / "outputs" / "x" / "e_frame.jpg").write_bytes(b"\xff\xd8FRAME")
    (tmp_path / "outputs" / "x" / "e_crop.jpg").write_bytes(b"\xff\xd8CROP")
    make_user(db, "sec", UserRole.SECURITY_OFFICER)
    s = _ingest(client, world["c1"].camera_id, ref="outputs/x/e_frame.jpg")
    h = auth_headers(login(client, "sec"))
    d = client.get(f"{API}/plate-reads/{s['plate_read_id']}", headers=h).json()
    assert d["evidence"]["crop_url"].endswith("evidence?kind=crop")
    assert client.get(d["evidence"]["frame_url"], headers=h).content == b"\xff\xd8FRAME"
    assert client.get(d["evidence"]["crop_url"], headers=h).content == b"\xff\xd8CROP"
    assert client.get(d["evidence"]["frame_url"]).status_code == 401
    assert len(_audit(db, "plate_read_evidence_view")) == 2


def test_evidence_path_traversal_refused(client, db, world, tmp_path, monkeypatch):
    root = tmp_path / "evidence_root"
    root.mkdir()
    (tmp_path / "secret_frame.jpg").write_bytes(b"TOP SECRET")
    monkeypatch.setattr(settings, "evidence_root", root)
    make_user(db, "sec", UserRole.SECURITY_OFFICER)
    h = auth_headers(login(client, "sec"))
    for ref in ("../secret_frame.jpg", str(tmp_path / "secret_frame.jpg")):
        s = _ingest(client, world["c1"].camera_id, ref=ref)
        r = client.get(f"{API}/plate-reads/{s['plate_read_id']}/evidence", headers=h)
        assert r.status_code == 404 and b"TOP SECRET" not in r.content


def test_plate_search_roles_reason_and_audit(client, db, world):
    for u, role in (("sec", UserRole.SECURITY_OFFICER), ("tr", UserRole.TRAFFIC_OFFICER),
                    ("man", UserRole.MANAGER)):
        make_user(db, u, role, zone_id=world["z1"].zone_id)
    _ingest(client, world["c1"].camera_id)
    _ingest(client, world["c2"].camera_id, ref="outputs/x/second_frame.jpg")
    url = f"{API}/plate-reads/search?plate_number=123&governorate_code=5"
    for u in ("tr", "man"):
        assert client.get(f"{url}&reason={REASON}", headers=auth_headers(login(client, u))).status_code == 403
    sec = auth_headers(login(client, "sec"))
    assert client.get(url, headers=sec).status_code == 422  # reason mandatory
    assert client.get(f"{API}/plate-reads/search?plate_number=12a&reason={REASON}", headers=sec).status_code == 422
    rows = client.get(f"{url}&reason={REASON}&case_number=CR-2026-114", headers=sec).json()
    assert len(rows) == 2 and {r["camera_id"] for r in rows} == {world["c1"].camera_id, world["c2"].camera_id}
    a = _audit(db, "plate_search")[0]
    assert a.reason == REASON and a.decision_context["case_number"] == "CR-2026-114"
    assert a.decision_context["results"] == 2 and a.ip_address == "testclient"


# ============================ 3.2 escalation ============================

def _panel_world(db, world, tiers=(UserRole.TRAFFIC_OFFICER, UserRole.SECURITY_OFFICER)):
    users = {}
    for tier in tiers:
        for i in range(3):
            name = f"{tier.value}_{i}"
            users[name] = make_user(db, name, tier, zone_id=world["z1"].zone_id)
    return users


def _answer_all(client, db, panel_id, answers):
    """answers: list of (gov, plate) for the panel's live assignments, in order."""
    db.expire_all()
    live = (db.query(PanelAssignment).filter(PanelAssignment.panel_id == panel_id,
                                             PanelAssignment.replaced_at.is_(None))
            .order_by(PanelAssignment.assignment_id).all())
    out = None
    for a, (gov, plate) in zip(live, answers):
        name = a.reviewer.username
        out = client.post(f"{API}/review_panel/assignments/{a.assignment_id}/verify",
                          json={"submitted_governorate_code": gov, "submitted_plate_number": plate},
                          headers=auth_headers(login(client, name)))
        assert out.status_code == 201, out.text
        if out.json()["panel_status"] != "open":
            break  # closed 2-of-3 or escalated: no further answers accepted
    return out.json()


def test_all_disagree_creates_next_tier_panel_that_can_resolve(client, db, world):
    _panel_world(db, world)
    s = _ingest(client, world["c1"].camera_id, w="5123", a="٥١٢٤")  # heads disagree -> panel
    first = s["panel_id"]
    assert first is not None
    out = _answer_all(client, db, first, [(5, "111"), (5, "222"), (5, "333")])
    assert out["escalated_to_tier"] == "security_officer"
    child_id = out["child_panel_id"]
    child = db.get(ReviewPanel, child_id)
    assert child.parent_panel_id == first and child.level == 2
    assert child.permission_tier == UserRole.SECURITY_OFFICER
    assert {a.reviewer.role for a in child.assignments} == {UserRole.SECURITY_OFFICER}
    assert len(child.assignments) == 3
    # the new panel's answers are hidden too
    a0 = child.assignments[0]
    view = client.get(f"{API}/review_panel/{child_id}", headers=auth_headers(login(client, a0.reviewer.username))).json()
    assert view["level"] == 2 and all(x["submitted_plate_number"] is None for x in view["assignments"])
    # the read's latest panel is now the child, and it resolves 2-of-3
    done = _answer_all(client, db, child_id, [(5, "123"), (5, "123"), (5, "999")])
    assert done["adopted_plate_number"] == "123"
    d = client.get(f"{API}/plate-reads/{s['plate_read_id']}",
                   headers=auth_headers(login(client, a0.reviewer.username))).json()
    assert d["panel_id"] == child_id and [p["level"] for p in d["panels"]] == [1, 2]
    assert d["governorate_code"] == 5 and d["plate_number"] == "123"


def test_escalation_without_enough_next_tier_users_is_audited_not_faked(client, db, world):
    _panel_world(db, world, tiers=(UserRole.TRAFFIC_OFFICER,))
    make_user(db, "only_sec", UserRole.SECURITY_OFFICER)
    s = _ingest(client, world["c1"].camera_id, w="5123", a="٥١٢٤")
    out = _answer_all(client, db, s["panel_id"], [(5, "1"), (5, "2"), (5, "3")])
    assert out["escalated_to_tier"] == "security_officer" and out["child_panel_id"] is None
    not_created = _audit(db, "review_panel_not_created")
    assert not_created and not_created[-1].decision_context["parent_panel_id"] == s["panel_id"]


# ========================= 3.2 reviewer timeout =========================

def _age_assignments(db, panel_id, minutes):
    old = datetime.now(timezone.utc) - timedelta(minutes=minutes)
    for a in db.query(PanelAssignment).filter(PanelAssignment.panel_id == panel_id):
        a.assigned_at = old
    db.commit()


def test_overdue_reviewer_is_replaced_and_logged(client, db, world):
    users = _panel_world(db, world, tiers=(UserRole.TRAFFIC_OFFICER,))
    make_user(db, "spare", UserRole.TRAFFIC_OFFICER, zone_id=world["z1"].zone_id)
    make_user(db, "admin", UserRole.SUPER_ADMIN)
    s = _ingest(client, world["c1"].camera_id, w="5123", a="٥١٢٤")
    pid = s["panel_id"]
    # one reviewer answers in time
    first = db.query(PanelAssignment).filter(PanelAssignment.panel_id == pid).order_by(PanelAssignment.assignment_id).first()
    on_panel = {a.reviewer.username for a in db.query(PanelAssignment).filter(PanelAssignment.panel_id == pid)}
    spare_name = ({"spare"} | set(users)) - on_panel
    client.post(f"{API}/review_panel/assignments/{first.assignment_id}/verify",
                json={"submitted_governorate_code": 5, "submitted_plate_number": "123"},
                headers=auth_headers(login(client, first.reviewer.username)))
    _age_assignments(db, pid, settings.panel_response_timeout_minutes + 5)

    admin = auth_headers(login(client, "admin"))
    res = client.post(f"{API}/review_panel/maintenance/replace-overdue", headers=admin).json()["results"]
    replaced = [r for r in res if r["replaced"]]
    unavailable = [r for r in res if not r["replaced"]]
    # 2 overdue, but only ONE spare user exists who is not already on the panel
    assert len(replaced) == 1 and len(unavailable) == 1
    db.expire_all()
    old = db.get(PanelAssignment, replaced[0]["assignment_id"])
    new = db.get(PanelAssignment, replaced[0]["new_assignment_id"])
    assert old.replaced_at is not None and old.replaced_reason == "timeout"
    assert new.reviewer.username in spare_name and new.panel_id == pid
    # the answered reviewer was never touched
    assert db.get(PanelAssignment, first.assignment_id).replaced_at is None
    # the replaced reviewer can no longer answer, nor see it in their queue
    oh = auth_headers(login(client, old.reviewer.username))
    assert client.post(f"{API}/review_panel/assignments/{old.assignment_id}/verify",
                       json={"submitted_governorate_code": 5, "submitted_plate_number": "123"},
                       headers=oh).status_code == 409
    assert all(m["assignment_id"] != old.assignment_id
               for m in client.get(f"{API}/review_panel/mine", headers=oh).json())
    # the replacement can, and it resolves the panel 2-of-3
    r = client.post(f"{API}/review_panel/assignments/{new.assignment_id}/verify",
                    json={"submitted_governorate_code": 5, "submitted_plate_number": "123"},
                    headers=auth_headers(login(client, new.reviewer.username)))
    assert r.json()["panel_status"] == "resolved_2of3"
    log = _audit(db, "panel_reviewer_replaced")[0].decision_context
    assert log["old_reviewer"] == old.reviewer_id and log["new_reviewer"] == new.reviewer_id
    assert _audit(db, "panel_reviewer_replacement_unavailable")


def test_not_yet_overdue_is_left_alone(client, db, world):
    _panel_world(db, world, tiers=(UserRole.TRAFFIC_OFFICER,))
    make_user(db, "spare", UserRole.TRAFFIC_OFFICER)
    make_user(db, "admin", UserRole.SUPER_ADMIN)
    _ingest(client, world["c1"].camera_id, w="5123", a="٥١٢٤")
    res = client.post(f"{API}/review_panel/maintenance/replace-overdue",
                      headers=auth_headers(login(client, "admin"))).json()
    assert res["results"] == []


# =========================== 3.2 golden export ===========================

def test_golden_export_only_full_2of3_and_marks_exported(client, db, world):
    _panel_world(db, world, tiers=(UserRole.TRAFFIC_OFFICER,))
    make_user(db, "admin", UserRole.SUPER_ADMIN)
    s1 = _ingest(client, world["c1"].camera_id, w="5123", a="٥١٢٤", ref="outputs/x/g1_frame.jpg")
    _answer_all(client, db, s1["panel_id"], [(5, "123"), (5, "123"), (5, "124")])
    s2 = _ingest(client, world["c1"].camera_id, w="6123", a="٦١٢٤", ref="outputs/x/g2_frame.jpg")
    _answer_all(client, db, s2["panel_id"], [(None, "777"), (None, "777"), (6, "123")])  # plate-only
    admin = auth_headers(login(client, "admin"))
    url = f"{API}/review_panel/export/golden.csv"
    assert client.get(url, headers=admin).status_code == 422
    body = client.get(f"{url}?reason=Monthly retraining export", headers=admin).content.decode("utf-8-sig")
    lines = body.strip().splitlines()
    assert lines[0] == "image_path,governorate,plate_number,panel_id,plate_read_id,resolved_at"
    assert len(lines) == 2 and lines[1].startswith("outputs/x/g1_crop.jpg,5,123,")
    db.expire_all()
    vs = db.query(ReviewerVerification).join(PanelAssignment).filter(PanelAssignment.panel_id == s1["panel_id"]).all()
    assert all(v.exported_for_training for v in vs)
    # second export: nothing new; with the flag: everything again
    again = client.get(f"{url}?reason=Monthly retraining export", headers=admin).content.decode("utf-8-sig")
    assert len(again.strip().splitlines()) == 1
    full = client.get(f"{url}?reason=Monthly retraining export&include_already_exported=true",
                      headers=admin).content.decode("utf-8-sig")
    assert len(full.strip().splitlines()) == 2
    a = _audit(db, "golden_export")
    assert [x.decision_context["rows"] for x in a] == [1, 0, 1]


# =========================== 3.3 thresholds ===========================

def test_scheduled_threshold_not_used_until_its_time(client, db, world):
    make_user(db, "admin", UserRole.SUPER_ADMIN)
    h = auth_headers(login(client, "admin"))
    base = {"module": "plate_read", "auto_pass_threshold": 0.95, "gray_zone_low": 0.75}
    now_row = client.post(f"{API}/cameras/threshold-config", json=base, headers=h).json()["threshold_config_id"]
    future = (datetime.now(timezone.utc) + timedelta(days=2)).isoformat()
    fut_row = client.post(f"{API}/cameras/threshold-config",
                          json={**base, "auto_pass_threshold": 0.5, "gray_zone_low": 0.4,
                                "effective_from": future},
                          headers=h).json()["threshold_config_id"]
    s = _ingest(client, world["c1"].camera_id, wc=0.96, ac=0.96)
    assert s["threshold_value_snapshot"] == 0.95  # the scheduled 0.5 is not in effect yet
    current = client.get(f"{API}/cameras/threshold-config", headers=h).json()
    assert [r["threshold_config_id"] for r in current] == [now_row]
    hist = {r["threshold_config_id"]: r["state"] for r in
            client.get(f"{API}/cameras/threshold-config/history?module=plate_read", headers=h).json()}
    assert hist == {now_row: "in_effect", fut_row: "scheduled"}

    # time passes: the scheduled row takes over, the old one becomes history
    db.get(ThresholdConfig, now_row).effective_from = datetime.now(timezone.utc) - timedelta(hours=1)
    db.get(ThresholdConfig, fut_row).effective_from = datetime.now(timezone.utc) - timedelta(seconds=1)
    db.commit()
    s2 = _ingest(client, world["c1"].camera_id, wc=0.96, ac=0.96, ref="outputs/x/later_frame.jpg")
    assert s2["threshold_value_snapshot"] == 0.5
    hist = {r["threshold_config_id"]: r["state"] for r in
            client.get(f"{API}/cameras/threshold-config/history", headers=h).json()}
    assert hist == {now_row: "superseded", fut_row: "in_effect"}


def test_threshold_validation_and_cancel(client, db):
    make_user(db, "admin", UserRole.SUPER_ADMIN)
    h = auth_headers(login(client, "admin"))
    url = f"{API}/cameras/threshold-config"
    assert client.post(url, json={"module": "plate_read", "auto_pass_threshold": 0.7, "gray_zone_low": 0.8},
                       headers=h).status_code == 422
    assert client.post(url, json={"module": "plate_read", "auto_pass_threshold": 1.2, "gray_zone_low": 0.8},
                       headers=h).status_code == 422
    past = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    assert client.post(url, json={"module": "plate_read", "auto_pass_threshold": 0.9, "gray_zone_low": 0.7,
                                  "effective_from": past}, headers=h).status_code == 422
    live = client.post(url, json={"module": "plate_read", "auto_pass_threshold": 0.9, "gray_zone_low": 0.7},
                       headers=h).json()["threshold_config_id"]
    future = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
    sched = client.post(url, json={"module": "plate_read", "auto_pass_threshold": 0.8, "gray_zone_low": 0.6,
                                   "effective_from": future}, headers=h).json()["threshold_config_id"]
    assert client.post(f"{url}/{live}/cancel", json={"reason": "wrong value entered"}, headers=h).status_code == 409
    assert client.post(f"{url}/{sched}/cancel", json={}, headers=h).status_code == 422
    assert client.post(f"{url}/{sched}/cancel", json={"reason": "measurement not finished"},
                       headers=h).json()["is_active"] is False
    states = {r["threshold_config_id"]: r["state"] for r in client.get(f"{url}/history", headers=h).json()}
    assert states[sched] == "cancelled_or_superseded_manually" and states[live] == "in_effect"
    assert _audit(db, "threshold_config_cancel")[0].reason == "measurement not finished"


# ========================== 3.3 model versions ==========================

def test_model_versions_list_detail_update(client, db, world):
    make_user(db, "admin", UserRole.SUPER_ADMIN)
    make_user(db, "man", UserRole.MANAGER)
    _ingest(client, world["c1"].camera_id)
    h = auth_headers(login(client, "admin"))
    assert client.get(f"{API}/model-versions/", headers=auth_headers(login(client, "man"))).status_code == 403
    rows = client.get(f"{API}/model-versions/", headers=h).json()
    assert {r["model_type"] for r in rows} == {"yolo_v8n", "crnn_western", "crnn_arabic"}
    western = next(r for r in rows if r["model_type"] == "crnn_western")
    d = client.get(f"{API}/model-versions/{western['model_version_id']}", headers=h).json()
    assert d["usage"]["plate_reads"] == 1
    url = f"{API}/model-versions/{western['model_version_id']}"
    assert client.patch(url, json={"is_active": False}, headers=h).status_code == 422
    assert client.patch(url, json={"reason": "nothing here"}, headers=h).status_code == 422
    metrics = {"exact_match": 0.5695, "char_similarity": 0.784, "eval_set": "val_151", "n": 151}
    r = client.patch(url, json={"eval_metrics": metrics, "is_active": False, "reason": "Recorded eval of 29-08"},
                     headers=h).json()
    assert r["eval_metrics"] == metrics and r["is_active"] is False
    a = _audit(db, "model_version_update")[0]
    assert a.reason == "Recorded eval of 29-08" and a.decision_context["is_active"] == {"from": True, "to": False}
    assert client.get(f"{API}/model-versions/?is_active=false", headers=h).json()[0]["model_version_id"] == \
        western["model_version_id"]
