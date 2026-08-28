"""End-to-end RBAC tests against docs/rbac_matrix.md, real HTTP requests
through the real app + a real (in-memory) DB. Covers: role-gate 403s across
every domain, zone/region scoping (the parts of the matrix a simple role
check can't express), severity-config versioning, blacklist composite-key
uniqueness, and review-panel own-assignment-only + hidden-until-submitted.
"""
from app.models.cameras import Camera, ModelVersion
from app.models.detections import Detection
from app.models.enums import ModelType, UserRole
from app.models.organization import Zone
from app.models.review_panel import PanelAssignment, ReviewPanel
from app.models.violations import SeverityWeightConfig, Violation

from tests.conftest import auth_headers, login, make_user

API = "/api/v1"


def seed_zone(db, name, region) -> Zone:
    z = Zone(name_ar=name, region=region)
    db.add(z)
    db.commit()
    db.refresh(z)
    return z


def seed_violation(db, zone: Zone, severity: float = 0.5) -> Violation:
    cam = Camera(zone_id=zone.zone_id, latitude=15.35, longitude=44.20, stream_url="rtsp://x")
    db.add(cam)
    db.commit()
    db.refresh(cam)

    mv = ModelVersion(model_type=ModelType.YOLO_V8N, version_tag="test")
    db.add(mv)
    db.commit()
    db.refresh(mv)

    det = Detection(camera_id=cam.camera_id, yolo_model_version_id=mv.model_version_id, frame_ref="x.jpg", yolo_confidence=0.9)
    db.add(det)
    db.commit()
    db.refresh(det)

    # version_number is UNIQUE - derive a fresh one each call rather than
    # hardcoding 1 (this helper may be called multiple times per test)
    existing_max = db.query(SeverityWeightConfig.version_number).order_by(SeverityWeightConfig.version_number.desc()).first()
    next_version = (existing_max[0] + 1) if existing_max else 1
    cfg = SeverityWeightConfig(version_number=next_version, weights={"a": 1})
    db.add(cfg)
    db.commit()
    db.refresh(cfg)

    v = Violation(
        detection_id=det.detection_id, camera_id=cam.camera_id, zone_id=zone.zone_id,
        violation_type="speeding", severity_score=severity, weight_config_id=cfg.weight_config_id,
    )
    db.add(v)
    db.commit()
    db.refresh(v)
    return v


# ---------------------------------------------------------------------------
# Role-gate 403s - one representative case per domain/endpoint
# ---------------------------------------------------------------------------

def test_security_officer_denied_from_violations(client, db):
    make_user(db, "sec", UserRole.SECURITY_OFFICER)
    token = login(client, "sec")
    r = client.get(f"{API}/violations/", headers=auth_headers(token))
    assert r.status_code == 403


def test_traffic_officer_denied_from_blacklist_view(client, db):
    make_user(db, "trf", UserRole.TRAFFIC_OFFICER)
    token = login(client, "trf")
    r = client.get(f"{API}/blacklist/", headers=auth_headers(token))
    assert r.status_code == 403


def test_manager_denied_from_adding_blacklist(client, db):
    make_user(db, "mgr", UserRole.MANAGER)
    token = login(client, "mgr")
    r = client.post(f"{API}/blacklist/", json={"governorate_code": 1, "plate_number": "123"}, headers=auth_headers(token))
    assert r.status_code == 403


def test_manager_denied_from_live_tracking(client, db):
    make_user(db, "mgr2", UserRole.MANAGER)
    token = login(client, "mgr2")
    r = client.get(f"{API}/cameras/live-tracking", headers=auth_headers(token))
    assert r.status_code == 403


def test_security_officer_sees_live_tracking(client, db):
    make_user(db, "sec2", UserRole.SECURITY_OFFICER)
    token = login(client, "sec2")
    r = client.get(f"{API}/cameras/live-tracking", headers=auth_headers(token))
    assert r.status_code == 200


def test_non_super_admin_denied_from_audit_log(client, db):
    for uname, role in [("t1", UserRole.TRAFFIC_OFFICER), ("s1", UserRole.SECURITY_OFFICER), ("m1", UserRole.MANAGER)]:
        make_user(db, uname, role)
        token = login(client, uname)
        r = client.get(f"{API}/audit/", headers=auth_headers(token))
        assert r.status_code == 403, f"{role} should be denied audit access"


def test_super_admin_allowed_audit_log(client, db):
    make_user(db, "root", UserRole.SUPER_ADMIN)
    token = login(client, "root")
    r = client.get(f"{API}/audit/", headers=auth_headers(token))
    assert r.status_code == 200


def test_non_super_admin_denied_threshold_config_write(client, db):
    make_user(db, "mgr3", UserRole.MANAGER)
    token = login(client, "mgr3")
    r = client.post(
        f"{API}/cameras/threshold-config",
        json={"module": "plate_read", "auto_pass_threshold": 0.9, "gray_zone_low": 0.6},
        headers=auth_headers(token),
    )
    assert r.status_code == 403


def test_non_super_admin_denied_user_management(client, db):
    make_user(db, "mgr4", UserRole.MANAGER)
    token = login(client, "mgr4")
    r = client.post(
        f"{API}/auth/users",
        json={"username": "new_person", "password": "x", "role": "traffic_officer"},
        headers=auth_headers(token),
    )
    assert r.status_code == 403


def test_non_super_admin_denied_responder_entity_create(client, db):
    make_user(db, "sec3", UserRole.SECURITY_OFFICER)
    token = login(client, "sec3")
    r = client.post(
        f"{API}/emergency-response/entities",
        json={"name": "X", "entity_type": "hospital", "latitude": 15.0, "longitude": 44.0, "channel_type": "mock"},
        headers=auth_headers(token),
    )
    assert r.status_code == 403


def test_unauthenticated_request_rejected_everywhere(client):
    for path in (f"{API}/violations/", f"{API}/blacklist/", f"{API}/audit/", f"{API}/incidents/active"):
        r = client.get(path)
        assert r.status_code == 401, path


# ---------------------------------------------------------------------------
# Zone / region scoping - not expressible by a role check alone
# ---------------------------------------------------------------------------

def test_traffic_officer_sees_only_own_zone_violations(client, db):
    zone_a = seed_zone(db, "A", region="North")
    zone_b = seed_zone(db, "B", region="South")
    seed_violation(db, zone_a, severity=0.9)
    seed_violation(db, zone_b, severity=0.5)

    make_user(db, "officer_a", UserRole.TRAFFIC_OFFICER, zone_id=zone_a.zone_id)
    token = login(client, "officer_a")
    r = client.get(f"{API}/violations/", headers=auth_headers(token))
    assert r.status_code == 200
    rows = r.json()
    assert len(rows) == 1
    assert rows[0]["zone_id"] == zone_a.zone_id


def test_manager_sees_all_zones_in_own_region_only(client, db):
    zone_a = seed_zone(db, "A", region="North")
    zone_b = seed_zone(db, "B", region="North")  # same region as A
    zone_c = seed_zone(db, "C", region="South")  # different region
    seed_violation(db, zone_a)
    seed_violation(db, zone_b)
    seed_violation(db, zone_c)

    make_user(db, "region_mgr", UserRole.MANAGER, zone_id=zone_a.zone_id)
    token = login(client, "region_mgr")
    r = client.get(f"{API}/violations/", headers=auth_headers(token))
    assert r.status_code == 200
    zone_ids_seen = {row["zone_id"] for row in r.json()}
    assert zone_ids_seen == {zone_a.zone_id, zone_b.zone_id}  # NOT zone_c


def test_super_admin_sees_every_zone(client, db):
    zone_a = seed_zone(db, "A", region="North")
    zone_b = seed_zone(db, "B", region="South")
    seed_violation(db, zone_a)
    seed_violation(db, zone_b)

    make_user(db, "root2", UserRole.SUPER_ADMIN)
    token = login(client, "root2")
    r = client.get(f"{API}/violations/", headers=auth_headers(token))
    assert len(r.json()) == 2


# ---------------------------------------------------------------------------
# Severity-weight-config versioning (AD-4.4)
# ---------------------------------------------------------------------------

def test_severity_config_versioning_never_mutates_past_version(client, db):
    make_user(db, "mgr5", UserRole.MANAGER)
    token = login(client, "mgr5")

    r1 = client.post(f"{API}/violations/severity-config", json={"weights": {"congestion": 0.5}}, headers=auth_headers(token))
    assert r1.status_code == 201
    assert r1.json()["version_number"] == 1

    r2 = client.post(f"{API}/violations/severity-config", json={"weights": {"congestion": 0.7}}, headers=auth_headers(token))
    assert r2.status_code == 201
    assert r2.json()["version_number"] == 2

    active = db.get(SeverityWeightConfig, r2.json()["weight_config_id"])
    old = db.get(SeverityWeightConfig, r1.json()["weight_config_id"])
    assert active.is_active is True
    assert old.is_active is False  # deactivated, not deleted or overwritten
    assert active.previous_version_id == old.weight_config_id
    assert old.weights == {"congestion": 0.5}  # untouched


# ---------------------------------------------------------------------------
# Blacklist composite-key uniqueness (AD-2.1)
# ---------------------------------------------------------------------------

def test_blacklist_duplicate_governorate_plate_rejected(client, db):
    make_user(db, "sec4", UserRole.SECURITY_OFFICER)
    token = login(client, "sec4")
    body = {"governorate_code": 5, "plate_number": "999888"}
    r1 = client.post(f"{API}/blacklist/", json=body, headers=auth_headers(token))
    assert r1.status_code == 201
    r2 = client.post(f"{API}/blacklist/", json=body, headers=auth_headers(token))
    assert r2.status_code == 409


# ---------------------------------------------------------------------------
# Review panel: own-assignment-only + hidden-until-submitted (AD-3.5/3.6)
# ---------------------------------------------------------------------------

def _seed_panel_with_three_reviewers(db):
    zone = seed_zone(db, "P", region="North")
    v = seed_violation(db, zone)  # gives us a real Detection to hang a PlateRead off of

    crnn_version = ModelVersion(model_type=ModelType.CRNN_WESTERN, version_tag="t")
    db.add(crnn_version)
    db.commit()
    db.refresh(crnn_version)

    from app.models.plate_reads import PlateRead
    plate_read = PlateRead(detection_id=v.detection_id, crnn_model_version_id=crnn_version.model_version_id)
    db.add(plate_read)
    db.commit()
    db.refresh(plate_read)

    panel = ReviewPanel(plate_read_id=plate_read.plate_read_id, permission_tier=UserRole.TRAFFIC_OFFICER)
    db.add(panel)
    db.commit()
    db.refresh(panel)

    reviewer_a = make_user(db, "rev_a", UserRole.TRAFFIC_OFFICER)
    reviewer_b = make_user(db, "rev_b", UserRole.TRAFFIC_OFFICER)
    reviewer_c = make_user(db, "rev_c", UserRole.TRAFFIC_OFFICER)

    assignments = []
    for reviewer in (reviewer_a, reviewer_b, reviewer_c):
        a = PanelAssignment(panel_id=panel.panel_id, reviewer_id=reviewer.user_id)
        db.add(a)
        db.commit()
        db.refresh(a)
        assignments.append(a)

    return panel, assignments


def test_reviewer_cannot_submit_someone_elses_assignment(client, db):
    panel, assignments = _seed_panel_with_three_reviewers(db)
    assignment_a = assignments[0]  # belongs to rev_a

    token_b = login(client, "rev_b")
    r = client.post(
        f"{API}/review_panel/assignments/{assignment_a.assignment_id}/verify",
        json={"submitted_plate_number": "999999"},
        headers=auth_headers(token_b),
    )
    assert r.status_code == 403


def test_reviewer_answers_hidden_until_own_submission(client, db):
    panel, assignments = _seed_panel_with_three_reviewers(db)
    assignment_a, assignment_b, _ = assignments

    token_a = login(client, "rev_a")
    r = client.post(
        f"{API}/review_panel/assignments/{assignment_a.assignment_id}/verify",
        json={"submitted_plate_number": "111111"},
        headers=auth_headers(token_a),
    )
    assert r.status_code == 201

    # rev_b has NOT submitted yet - must NOT see rev_a's value
    token_b = login(client, "rev_b")
    r = client.get(f"{API}/review_panel/{panel.panel_id}", headers=auth_headers(token_b))
    assert r.status_code == 200
    body = r.json()
    a_entry = next(x for x in body["assignments"] if x["reviewer_id"] == assignment_a.reviewer_id)
    assert a_entry["has_submitted"] is True
    assert a_entry["submitted_plate_number"] is None  # hidden

    # now rev_b submits their own - should then be able to see rev_a's value
    r = client.post(
        f"{API}/review_panel/assignments/{assignment_b.assignment_id}/verify",
        json={"submitted_plate_number": "222222"},
        headers=auth_headers(token_b),
    )
    assert r.status_code == 201
    r = client.get(f"{API}/review_panel/{panel.panel_id}", headers=auth_headers(token_b))
    a_entry = next(x for x in r.json()["assignments"] if x["reviewer_id"] == assignment_a.reviewer_id)
    assert a_entry["submitted_plate_number"] == "111111"  # now revealed
