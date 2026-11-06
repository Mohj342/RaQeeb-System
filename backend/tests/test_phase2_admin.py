"""Phase 2 - administration completeness (spec items 2.1 - 2.6)."""
import pytest

from app.models.audit import AuditLog
from app.models.auth_tokens import RefreshToken
from app.models.blacklist import BlacklistEntry, BlacklistMatch
from app.models.cameras import Camera
from app.models.enums import UserRole
from app.models.organization import AppUser, Governorate, Zone
from tests.conftest import TEST_PASSWORD, auth_headers, login, make_user
from tests.test_live_pipeline import payload, post

API = "/api/v1"
REASON = "Requested by the regional office"


@pytest.fixture
def zone(db):
    z = Zone(name_ar="منطقة الاختبار", region="North")
    db.add(z)
    db.commit()
    return z


@pytest.fixture
def admin(client, db):
    make_user(db, "admin", UserRole.SUPER_ADMIN)
    return auth_headers(login(client, "admin"))


def _audit(db, action):
    db.expire_all()
    return db.query(AuditLog).filter(AuditLog.action_type == action).all()


# =============================== 2.1 users ===============================

def test_user_list_and_detail_are_super_admin_only(client, db, admin, zone):
    make_user(db, "man", UserRole.MANAGER, zone_id=zone.zone_id)
    rows = client.get(f"{API}/auth/users?role=manager", headers=admin).json()
    assert [r["username"] for r in rows] == ["man"]
    assert client.get(f"{API}/auth/users/{rows[0]['user_id']}", headers=admin).json()["is_active"] is True
    assert client.get(f"{API}/auth/users", headers=auth_headers(login(client, "man"))).status_code == 403


def test_deactivation_needs_reason_revokes_sessions_and_blocks_login(client, db, admin):
    u = make_user(db, "officer", UserRole.TRAFFIC_OFFICER)
    login(client, "officer")
    url = f"{API}/auth/users/{u.user_id}"
    assert client.patch(url, json={"is_active": False}, headers=admin).status_code == 422
    r = client.patch(url, json={"is_active": False, "reason": REASON}, headers=admin)
    assert r.status_code == 200 and r.json()["is_active"] is False
    db.expire_all()
    assert db.query(RefreshToken).filter(RefreshToken.user_id == u.user_id,
                                         RefreshToken.revoked_at.is_(None)).count() == 0
    assert client.post(f"{API}/auth/login", json={"username": "officer", "password": TEST_PASSWORD}).status_code == 401
    row = _audit(db, "user_update")[-1]
    assert row.reason == REASON and row.decision_context["refresh_tokens_revoked"] == 1


def test_role_change_needs_reason_and_is_audited(client, db, admin):
    u = make_user(db, "officer", UserRole.TRAFFIC_OFFICER)
    url = f"{API}/auth/users/{u.user_id}"
    assert client.patch(url, json={"role": "security_officer"}, headers=admin).status_code == 422
    r = client.patch(url, json={"role": "security_officer", "reason": REASON}, headers=admin)
    assert r.json()["role"] == "security_officer"
    assert _audit(db, "user_update")[-1].decision_context["role"] == {"from": "traffic_officer",
                                                                      "to": "security_officer"}


def test_super_admin_cannot_deactivate_or_demote_self(client, db, admin):
    me = db.query(AppUser).filter(AppUser.username == "admin").one()
    make_user(db, "admin2", UserRole.SUPER_ADMIN)  # not the last one - still refused for self
    url = f"{API}/auth/users/{me.user_id}"
    assert client.patch(url, json={"is_active": False, "reason": REASON}, headers=admin).status_code == 409
    assert client.patch(url, json={"role": "manager", "reason": REASON}, headers=admin).status_code == 409


def test_last_super_admin_cannot_be_removed_but_others_can(client, db, admin):
    other = make_user(db, "admin2", UserRole.SUPER_ADMIN)
    h2 = auth_headers(login(client, "admin2"))
    me = db.query(AppUser).filter(AppUser.username == "admin").one()
    # admin demotes admin2 -> allowed (admin remains)
    assert client.patch(f"{API}/auth/users/{other.user_id}", json={"role": "manager", "reason": REASON},
                        headers=admin).status_code == 200
    # admin2 is now a manager: its token no longer passes the role check
    assert client.patch(f"{API}/auth/users/{me.user_id}", json={"is_active": False, "reason": REASON},
                        headers=h2).status_code == 403


def test_last_super_admin_guard_counts_only_active_admins(client, db, admin):
    # a second, INACTIVE super admin does not count: the guard must still hold
    other = make_user(db, "admin2", UserRole.SUPER_ADMIN)
    other.is_active = False
    db.commit()
    me = db.query(AppUser).filter(AppUser.username == "admin").one()
    third = make_user(db, "admin3", UserRole.SUPER_ADMIN)
    h3 = auth_headers(login(client, "admin3"))
    # admin3 deactivates admin -> fine (admin3 still active)
    assert client.patch(f"{API}/auth/users/{me.user_id}", json={"is_active": False, "reason": REASON},
                        headers=h3).status_code == 200
    # now admin3 is the last active one: nobody can remove it (self-guard says 409 too)
    assert client.patch(f"{API}/auth/users/{third.user_id}", json={"is_active": False, "reason": REASON},
                        headers=h3).status_code == 409


def test_user_zone_must_exist_and_be_active(client, db, admin, zone):
    u = make_user(db, "officer", UserRole.TRAFFIC_OFFICER)
    assert client.patch(f"{API}/auth/users/{u.user_id}", json={"zone_id": 9999}, headers=admin).status_code == 404
    zone.is_active = False
    db.commit()
    assert client.patch(f"{API}/auth/users/{u.user_id}", json={"zone_id": zone.zone_id},
                        headers=admin).status_code == 404


# =============================== 2.2 zones ===============================

def test_zone_crud_and_roles(client, db, admin):
    make_user(db, "man", UserRole.MANAGER)
    man = auth_headers(login(client, "man"))
    assert client.post(f"{API}/zones", json={"name_ar": "ذمار", "region": "الوسط"}, headers=man).status_code == 403
    z = client.post(f"{API}/zones", json={"name_ar": "ذمار", "region": "الوسط"}, headers=admin).json()
    assert z["is_active"] is True
    r = client.patch(f"{API}/zones/{z['zone_id']}", json={"name_ar": "ذمار المدينة"}, headers=admin)
    assert r.json()["name_ar"] == "ذمار المدينة"
    assert [x["name_ar"] for x in client.get(f"{API}/zones", headers=man).json()] == ["ذمار المدينة"]
    assert {a.action_type for a in db.query(AuditLog)} >= {"zone_create", "zone_update"}


def test_zone_deactivation_blocked_while_in_use(client, db, admin, zone):
    cam = Camera(zone_id=zone.zone_id, latitude=15, longitude=44, stream_url="http://10.0.0.2/video")
    db.add(cam)
    db.commit()
    url = f"{API}/zones/{zone.zone_id}/deactivate"
    assert client.post(url, json={}, headers=admin).status_code == 422  # reason mandatory
    r = client.post(url, json={"reason": REASON}, headers=admin)
    assert r.status_code == 409 and "1 active camera" in r.json()["detail"]
    cam.is_active = False
    make_user(db, "officer", UserRole.TRAFFIC_OFFICER, zone_id=zone.zone_id)
    db.commit()
    assert "1 active user" in client.post(url, json={"reason": REASON}, headers=admin).json()["detail"]
    db.query(AppUser).filter(AppUser.username == "officer").one().is_active = False
    db.commit()
    assert client.post(url, json={"reason": REASON}, headers=admin).json()["is_active"] is False
    assert client.post(url, json={"reason": REASON}, headers=admin).status_code == 409  # already inactive
    assert client.post(f"{API}/zones/{zone.zone_id}/reactivate", json={"reason": REASON},
                       headers=admin).json()["is_active"] is True
    assert _audit(db, "zone_deactivate")[0].reason == REASON


# ============================== 2.3 cameras ==============================

@pytest.mark.parametrize("url", ["ftp://10.0.0.2/x", "http:///nohost", "not a url", "rtsp://host:99999/x",
                                 "javascript:alert(1)"])
def test_invalid_stream_urls_rejected(client, admin, zone, url):
    body = {"zone_id": zone.zone_id, "latitude": 15, "longitude": 44, "stream_url": url}
    assert client.post(f"{API}/cameras/", json=body, headers=admin).status_code == 422


def test_credentials_in_stream_url_never_returned(client, db, admin, zone):
    body = {"zone_id": zone.zone_id, "latitude": 15, "longitude": 44,
            "stream_url": "rtsp://admin:Secr3t@10.0.0.5:554/live"}
    cam_id = client.post(f"{API}/cameras/", json=body, headers=admin).json()["camera_id"]
    detail = client.get(f"{API}/cameras/{cam_id}", headers=admin)
    listing = client.get(f"{API}/cameras/", headers=admin)
    for r in (detail, listing):
        assert "Secr3t" not in r.text and "admin:" not in r.text
    assert detail.json()["stream_url"] == "rtsp://***:***@10.0.0.5:554/live"
    # the stored value is intact (the edge needs it)
    assert db.get(Camera, cam_id).stream_url.endswith("admin:Secr3t@10.0.0.5:554/live")


def test_camera_update_audits_change_but_not_url_value(client, db, admin, zone):
    body = {"zone_id": zone.zone_id, "latitude": 15, "longitude": 44, "stream_url": "http://10.0.0.5/video"}
    cam_id = client.post(f"{API}/cameras/", json=body, headers=admin).json()["camera_id"]
    r = client.patch(f"{API}/cameras/{cam_id}", json={"stream_url": "rtsp://u:pw-xyz@10.0.0.6/live", "latitude": 15.5},
                     headers=admin)
    assert r.status_code == 200 and r.json()["latitude"] == 15.5
    ctx = _audit(db, "camera_update")[0].decision_context
    assert ctx["stream_url"] == "changed" and "pw-xyz" not in str(ctx)
    assert ctx["latitude"] == {"from": 15.0, "to": 15.5}


def test_camera_deactivate_reactivate(client, db, admin, zone):
    body = {"zone_id": zone.zone_id, "latitude": 15, "longitude": 44, "stream_url": "http://10.0.0.5/video"}
    cam_id = client.post(f"{API}/cameras/", json=body, headers=admin).json()["camera_id"]
    assert client.post(f"{API}/cameras/{cam_id}/deactivate", json={}, headers=admin).status_code == 422
    assert client.post(f"{API}/cameras/{cam_id}/deactivate", json={"reason": REASON},
                       headers=admin).json()["is_active"] is False
    assert client.get(f"{API}/cameras/?is_active=false", headers=admin).json()[0]["camera_id"] == cam_id
    assert client.post(f"{API}/cameras/{cam_id}/reactivate", json={"reason": REASON},
                       headers=admin).json()["is_active"] is True


def test_edge_heartbeat_updates_status_and_health(client, db, admin, zone):
    cam = Camera(zone_id=zone.zone_id, latitude=15, longitude=44, stream_url="http://10.0.0.5/video")
    db.add(cam)
    db.commit()
    assert client.get("/health").json()["edge"] == "unknown"
    assert client.get(f"{API}/cameras/{cam.camera_id}", headers=admin).json()["connection_status"] == "unknown"
    beat = {"cameras": [{"camera_id": cam.camera_id, "last_frame_at": "2026-11-05T20:00:00+03:00"},
                        {"camera_id": 999}]}
    assert client.post(f"{API}/edge/heartbeat", json=beat).status_code == 401
    assert client.post(f"{API}/edge/heartbeat", json=beat, headers={"X-Edge-Key": "wrong"}).status_code == 401
    r = client.post(f"{API}/edge/heartbeat", json=beat, headers={"X-Edge-Key": "test-edge-key"})
    assert r.status_code == 200 and r.json()["updated"] == [cam.camera_id] and r.json()["unknown_cameras"] == [999]
    d = client.get(f"{API}/cameras/{cam.camera_id}", headers=admin).json()
    assert d["connection_status"] == "online" and d["last_frame_at"] is not None
    assert client.get("/health").json()["edge"] == "online"


def test_stale_heartbeat_reported(client, db, admin, zone):
    from datetime import datetime, timedelta, timezone
    cam = Camera(zone_id=zone.zone_id, latitude=15, longitude=44, stream_url="http://10.0.0.5/video",
                 last_heartbeat_at=datetime.now(timezone.utc) - timedelta(minutes=5))
    db.add(cam)
    db.commit()
    assert client.get(f"{API}/cameras/{cam.camera_id}", headers=admin).json()["connection_status"] == "stale"
    assert client.get("/health").json()["edge"] == "stale"


# ============================ 2.4 governorates ============================

def test_governorates_list_all_22_without_inventing_names(client, db, admin):
    db.add(Governorate(governorate_code=5, name_ar="رمز المحافظة 5"))
    db.commit()
    rows = client.get(f"{API}/governorates", headers=admin).json()
    assert [r["governorate_code"] for r in rows] == list(range(1, 23))
    assert all(r["named"] is False for r in rows)
    assert rows[0]["name_ar"] == "رمز المحافظة 1"
    assert db.query(Governorate).count() == 1  # a read writes nothing


def test_governorate_rename_super_admin_only_and_audited(client, db, admin):
    make_user(db, "sec", UserRole.SECURITY_OFFICER)
    assert client.patch(f"{API}/governorates/3", json={"name_ar": "اسم"},
                        headers=auth_headers(login(client, "sec"))).status_code == 403
    assert client.patch(f"{API}/governorates/23", json={"name_ar": "اسم"}, headers=admin).status_code == 422
    assert client.patch(f"{API}/governorates/0", json={"name_ar": "اسم"}, headers=admin).status_code == 422
    r = client.patch(f"{API}/governorates/3", json={"name_ar": "  محافظة   تجريبية "}, headers=admin)
    assert r.json() == {"governorate_code": 3, "name_ar": "محافظة تجريبية", "named": True}
    row = next(g for g in client.get(f"{API}/governorates", headers=admin).json() if g["governorate_code"] == 3)
    assert row["named"] is True
    assert _audit(db, "governorate_rename")[0].decision_context == {"from": None, "to": "محافظة تجريبية"}


# ============================== 2.5 blacklist ==============================

@pytest.fixture
def sec(client, db):
    make_user(db, "sec", UserRole.SECURITY_OFFICER)
    return auth_headers(login(client, "sec"))


def _add(client, h, gov, plate, reason=None):
    return client.post(f"{API}/blacklist/", json={"governorate_code": gov, "plate_number": plate, "reason": reason},
                       headers=h)


def test_blacklist_input_validation(client, sec):
    assert _add(client, sec, 23, "123").status_code == 422
    assert _add(client, sec, 0, "123").status_code == 422
    assert _add(client, sec, 5, "1234567").status_code == 422
    assert _add(client, sec, 5, "12a").status_code == 422
    assert _add(client, sec, 5, "123").status_code == 201


def test_deactivate_requires_reason_and_stops_matching(client, db, sec):
    bid = _add(client, sec, 5, "123", "مطلوبة").json()["blacklist_id"]
    zone = Zone(name_ar="z", region="r")
    db.add(zone)
    db.commit()
    cam = Camera(zone_id=zone.zone_id, latitude=15, longitude=44, stream_url="http://10.0.0.5/video")
    db.add(cam)
    db.commit()

    assert client.patch(f"{API}/blacklist/{bid}", json={"is_active": False}, headers=sec).status_code == 422
    assert client.patch(f"{API}/blacklist/{bid}", json={"is_active": False, "reason": "  x  "},
                        headers=sec).status_code == 422
    r = client.patch(f"{API}/blacklist/{bid}", json={"is_active": False, "reason": "Vehicle recovered"}, headers=sec)
    assert r.status_code == 200 and r.json()["is_active"] is False and r.json()["deactivated_at"]
    assert client.patch(f"{API}/blacklist/{bid}", json={"is_active": False, "reason": "again please"},
                        headers=sec).status_code == 409

    s = post(client, payload(cam.camera_id, "5123", 0.97, "٥١٢٣", 0.95, ref="outputs/x/a.jpg")).json()
    assert s["matches"] == []  # inactive entries are never matched

    client.patch(f"{API}/blacklist/{bid}", json={"is_active": True, "reason": "Stolen again"}, headers=sec)
    s = post(client, payload(cam.camera_id, "5123", 0.97, "٥١٢٣", 0.95, ref="outputs/x/b.jpg")).json()
    assert [m["match_type"] for m in s["matches"]] == ["confirmed_full"]


def test_readding_an_inactive_entry_is_409_not_500(client, sec):
    bid = _add(client, sec, 7, "4455").json()["blacklist_id"]
    client.patch(f"{API}/blacklist/{bid}", json={"is_active": False, "reason": "Vehicle recovered"}, headers=sec)
    r = _add(client, sec, 7, "4455")
    assert r.status_code == 409 and "reactivate" in r.json()["detail"]


def test_manager_can_view_but_not_change(client, db, sec):
    bid = _add(client, sec, 7, "4455").json()["blacklist_id"]
    make_user(db, "man", UserRole.MANAGER)
    man = auth_headers(login(client, "man"))
    assert client.get(f"{API}/blacklist/", headers=man).status_code == 200
    assert client.patch(f"{API}/blacklist/{bid}", json={"is_active": False, "reason": "Vehicle recovered"},
                        headers=man).status_code == 403


def test_history_from_audit_log(client, sec):
    bid = _add(client, sec, 7, "4455", "مطلوبة للتحقيق").json()["blacklist_id"]
    client.patch(f"{API}/blacklist/{bid}", json={"is_active": False, "reason": "Vehicle recovered"}, headers=sec)
    client.patch(f"{API}/blacklist/{bid}", json={"is_active": True, "reason": "Stolen again"}, headers=sec)
    h = client.get(f"{API}/blacklist/{bid}/history", headers=sec).json()
    assert [(x["action"], x["reason"]) for x in h["history"]] == [
        ("blacklist_add", "مطلوبة للتحقيق"),
        ("blacklist_deactivate", "Vehicle recovered"),
        ("blacklist_reactivate", "Stolen again"),
    ]
    assert client.get(f"{API}/blacklist/99999/history", headers=sec).status_code == 404


def test_search_filters(client, sec):
    _add(client, sec, 5, "111", "سرقة")
    _add(client, sec, 6, "111", "حادث هروب")
    bid = _add(client, sec, 5, "222", "سرقة").json()["blacklist_id"]
    client.patch(f"{API}/blacklist/{bid}", json={"is_active": False, "reason": "Vehicle recovered"}, headers=sec)
    get = lambda q: client.get(f"{API}/blacklist/?{q}", headers=sec).json()
    assert len(get("")) == 2  # default: active only
    assert len(get("status_filter=all")) == 3
    assert [r["plate_number"] for r in get("status_filter=inactive")] == ["222"]
    assert [r["governorate_code"] for r in get("plate_number=111&governorate_code=6")] == [6]
    assert [r["governorate_code"] for r in get("reason_contains=هروب")] == [6]
    assert client.get(f"{API}/blacklist/?status_filter=bogus", headers=sec).status_code == 422


CSV = (
    "governorate_code,plate_number,reason,vehicle_type\n"
    "5,123,سرقة,private\n"          # 2 ok
    "23,123,,\n"                     # 3 bad governorate
    "5,1234567,,\n"                  # 4 bad plate
    "5,123,dup,\n"                   # 5 duplicate in file
    "6,777,,spaceship\n"             # 6 bad vehicle type
    "7,888,,\n"                      # 7 already in DB
    "8,999,,taxi\n"                  # 8 ok
)


def test_csv_import_report_and_audit(client, db, admin, sec):
    _add(client, sec, 7, "888")
    files = {"file": ("bl.csv", CSV.encode("utf-8"), "text/csv")}
    assert client.post(f"{API}/blacklist/import", files=files, data={"reason": REASON},
                       headers=sec).status_code == 403
    assert client.post(f"{API}/blacklist/import", files=files, headers=admin).status_code == 422
    r = client.post(f"{API}/blacklist/import", files=files, data={"reason": REASON}, headers=admin)
    assert r.status_code == 200
    body = r.json()
    assert body["accepted_count"] == 2 and [a["line"] for a in body["accepted"]] == [2, 8]
    causes = {x["line"]: x["reason"] for x in body["rejected"]}
    assert causes == {3: "governorate_code must be 1-22", 4: "plate_number must be 1-6 digits",
                      5: "duplicate of an earlier line in this file", 6: "unknown vehicle_type 'spaceship'",
                      7: "already in the blacklist"}
    batch = _audit(db, "blacklist_import_batch")[0]
    assert batch.reason == REASON and batch.decision_context["accepted"] == 2
    assert len(_audit(db, "blacklist_import")) == 2
    # each imported entry has its own history
    hist = client.get(f"{API}/blacklist/{body['accepted'][0]['blacklist_id']}/history", headers=sec).json()
    assert hist["history"][0]["action"] == "blacklist_import"


def test_csv_import_rejects_bad_header_and_encoding(client, admin):
    bad_header = {"file": ("x.csv", b"gov,plate\n5,123\n", "text/csv")}
    assert client.post(f"{API}/blacklist/import", files=bad_header, data={"reason": REASON},
                       headers=admin).status_code == 422
    latin = {"file": ("x.csv", "governorate_code,plate_number\n5,1\xe9\n".encode("latin-1"), "text/csv")}
    assert client.post(f"{API}/blacklist/import", files=latin, data={"reason": REASON},
                       headers=admin).status_code == 422


# =============================== 2.6 alerts ===============================

@pytest.fixture
def alert(client, db, sec):
    _add(client, sec, 5, "123", "مطلوبة")
    zone = Zone(name_ar="z", region="r")
    db.add(zone)
    db.commit()
    cam = Camera(zone_id=zone.zone_id, latitude=15, longitude=44, stream_url="http://10.0.0.5/video")
    db.add(cam)
    db.commit()
    s = post(client, payload(cam.camera_id, "5123", 0.97, "٥١٢٣", 0.95, ref="outputs/x/alert.jpg")).json()
    return s["matches"][0]["match_id"]


def test_alert_workflow_new_ack_resolve(client, db, sec, alert):
    rows = client.get(f"{API}/blacklist/alerts?alert_status=new", headers=sec).json()
    assert [r["match_id"] for r in rows] == [alert]
    # cannot close what nobody has acknowledged
    r = client.post(f"{API}/blacklist/alerts/{alert}/resolve", json={"outcome": "true_match", "note": "Vehicle stopped"},
                    headers=sec)
    assert r.status_code == 409
    a = client.post(f"{API}/blacklist/alerts/{alert}/ack", json={"note": "Patrol 3 dispatched"}, headers=sec).json()
    assert a["alert_status"] == "acknowledged" and a["ack_note"] == "Patrol 3 dispatched"
    assert client.post(f"{API}/blacklist/alerts/{alert}/ack", json={}, headers=sec).status_code == 409
    assert client.post(f"{API}/blacklist/alerts/{alert}/resolve", json={"outcome": "maybe", "note": "Vehicle stopped"},
                       headers=sec).status_code == 422
    assert client.post(f"{API}/blacklist/alerts/{alert}/resolve", json={"outcome": "false_match"},
                       headers=sec).status_code == 422  # note mandatory
    done = client.post(f"{API}/blacklist/alerts/{alert}/resolve",
                       json={"outcome": "false_match", "note": "Different car, plate misread"}, headers=sec).json()
    assert done["alert_status"] == "resolved" and done["resolution"] == "false_match"
    assert client.post(f"{API}/blacklist/alerts/{alert}/resolve",
                       json={"outcome": "true_match", "note": "change my mind"}, headers=sec).status_code == 409
    db.expire_all()
    m = db.get(BlacklistMatch, alert)
    assert m.resolution == "false_match" and m.resolved_by is not None and m.acknowledged_by is not None
    res = _audit(db, "blacklist_alert_resolve")[0]
    assert res.decision_context["outcome"] == "false_match" and res.reason == "Different car, plate misread"
    assert client.get(f"{API}/blacklist/alerts?alert_status=resolved", headers=sec).json()[0]["match_id"] == alert


def test_alert_actions_role_gated(client, db, alert):
    make_user(db, "man", UserRole.MANAGER)
    man = auth_headers(login(client, "man"))
    assert client.post(f"{API}/blacklist/alerts/{alert}/ack", json={}, headers=man).status_code == 403
    assert client.post(f"{API}/blacklist/alerts/99999/ack", json={},
                       headers=auth_headers(login(client, "sec"))).status_code == 404
