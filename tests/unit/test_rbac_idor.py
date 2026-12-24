"""Unit tests cho phân quyền RBAC, chống IDOR ở tầng truy vấn và minh bạch hai chiều (NT5, F5)."""
from __future__ import annotations

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app.db import utcnow
from app.main import app
from app.models.device import Device, DeviceToken
from app.security.deps import hash_token
from app.security.devices_auth import authenticate_device_token
from tests.conftest import _register_and_login

pytestmark = pytest.mark.unit


def test_parent_cannot_access_another_parents_child_or_policy_idor(client: TestClient):
    """Phụ huynh B truy cập tài nguyên của phụ huynh A phải nhận 404 (chống IDOR tại tầng truy vấn)."""
    with TestClient(app) as client_a, TestClient(app) as client_b:
        _register_and_login(client_a, "parent_a@openpact.app", "StrongPassA#2026", "Parent A")
        child_a = client_a.post("/children", json={"display_name": "Bé A"}).json()

        _register_and_login(client_b, "parent_b@openpact.app", "StrongPassB#2026", "Parent B")

        assert client_b.get(f"/policy/children/{child_a['id']}").status_code == 404
        assert client_b.put(f"/policy/children/{child_a['id']}", json={"quota_weekday_min": 10}).status_code == 404
        assert client_b.get(f"/reports/children/{child_a['id']}/summary").status_code == 404
        assert client_b.delete(f"/children/{child_a['id']}").status_code == 404
        assert client_b.post("/enroll/code", json={"child_id": child_a["id"]}).status_code == 404


def test_child_view_rbac_read_only_and_audit_redaction(parent_client: TestClient):
    """Tài khoản child-view chỉ xem dữ liệu của chính mình, ẩn IP/actor trong audit, không sửa được luật (NT5, F5)."""
    c1 = parent_client.post("/children", json={"display_name": "Minh Khôi"}).json()
    c2 = parent_client.post("/children", json={"display_name": "Gia Hân"}).json()

    # Phụ huynh tạo thay đổi policy cho c1 để sinh AuditLog có IP
    put_pol = parent_client.put(f"/policy/children/{c1['id']}", json={"quota_weekday_min": 75})
    assert put_pol.status_code == 200

    # Tạo tài khoản child-view gắn với c1
    va = parent_client.post(
        f"/children/{c1['id']}/view-account",
        json={"email": "khoi_view@openpact.app", "password": "KhoiView#2026"},
    )
    assert va.status_code == 201

    with TestClient(app) as child_tc:
        login = child_tc.post("/auth/login", json={"email": "khoi_view@openpact.app", "password": "KhoiView#2026"})
        assert login.status_code == 200
        assert login.json()["user"]["role"] == "child-view"
        child_tc.headers.update({"X-CSRF-Token": login.json()["csrf_token"]})

        # Xem được danh sách chỉ có chính mình
        children = child_tc.get("/children").json()
        assert len(children) == 1 and children[0]["id"] == c1["id"]

        # Xem được chính sách và báo cáo của mình
        assert child_tc.get(f"/policy/children/{c1['id']}").status_code == 200
        assert child_tc.get(f"/reports/children/{c1['id']}/summary").status_code == 200

        # Xem được nhật ký thay đổi luật nhưng đã lược bỏ IP và actor_id
        rules_log = child_tc.get(f"/audit/children/{c1['id']}/rules")
        assert rules_log.status_code == 200
        entries = rules_log.json()
        assert len(entries) >= 1
        assert "ip" not in entries[0]
        assert "actor_id" not in entries[0]
        assert entries[0]["by"] in ("Phụ huynh", "Con")

        # Bị chặn 403 khi cố sửa luật, tạo trẻ, xóa dữ liệu hoặc xem audit tổng phụ huynh
        assert child_tc.put(f"/policy/children/{c1['id']}", json={"quota_weekday_min": 999}).status_code == 403
        assert child_tc.post("/children", json={"display_name": "Hack"}).status_code == 403
        assert child_tc.delete(f"/reports/children/{c1['id']}/data").status_code == 403
        assert child_tc.get("/audit").status_code == 403

        # Không xem được dữ liệu của anh/chị/em khác (c2 -> 404)
        assert child_tc.get(f"/reports/children/{c2['id']}/summary").status_code == 404


def test_device_token_revocation_and_expiration(db_session, parent_client: TestClient):
    """Token thiết bị bị thu hồi hoặc hết hạn phải bị từ chối khi xác thực (F5)."""
    child = parent_client.post("/children", json={"display_name": "Bé Bo"}).json()
    code_resp = parent_client.post("/enroll/code", json={"child_id": child["id"]}).json()

    with TestClient(app) as agent_tc:
        claim = agent_tc.post(
            "/enroll/claim",
            json={"code": code_resp["code"], "fingerprint": "fp-device-test-12345", "device_name": "Win11-Lab"},
        )
        assert claim.status_code == 200
        access_tok = claim.json()["access_token"]
        device_id = claim.json()["device_id"]

    # Token hợp lệ ban đầu
    assert authenticate_device_token(db_session, access_tok, kind="access") is not None

    # Hết hạn -> bị từ chối
    tok_row = db_session.query(DeviceToken).filter(DeviceToken.token_hash == hash_token(access_tok)).one()
    tok_row.expires_at = utcnow() - timedelta(seconds=5)
    db_session.commit()
    assert authenticate_device_token(db_session, access_tok, kind="access") is None

    # Phục hồi hạn nhưng device bị revoked -> vẫn bị từ chối
    tok_row.expires_at = utcnow() + timedelta(minutes=10)
    dev = db_session.get(Device, device_id)
    dev.status = "revoked"
    db_session.commit()
    assert authenticate_device_token(db_session, access_tok, kind="access") is None


def test_admin_role_audit_endpoint_and_non_admin_denied(db_session, parent_client: TestClient):
    """Vai trò admin xem được GET /audit/admin/all, còn parent và child-view bị chặn 403 (F5 RBAC)."""
    from app.models.user import User

    c1 = parent_client.post("/children", json={"display_name": "Bé Bi"}).json()
    parent_client.post(f"/children/{c1['id']}/view-account", json={"email": "bi_view@openpact.app", "password": "BiViewPass#2026"})

    # Parent không có quyền admin -> 403
    assert parent_client.get("/audit/admin/all").status_code == 403

    # Child-view không có quyền admin -> 403
    with TestClient(app) as child_tc:
        c_log = child_tc.post("/auth/login", json={"email": "bi_view@openpact.app", "password": "BiViewPass#2026"})
        assert c_log.status_code == 200
        assert child_tc.get("/audit/admin/all").status_code == 403

    # Admin -> 200 và đọc được log hệ thống
    with TestClient(app) as admin_tc:
        _register_and_login(admin_tc, "sec_admin@openpact.app", "AdminStrong#2026", "Admin")
        u = db_session.query(User).filter(User.email == "sec_admin@openpact.app").one()
        u.role = "admin"
        db_session.commit()

        res = admin_tc.get("/audit/admin/all")
        assert res.status_code == 200
        actions = {item["action"] for item in res.json()}
        assert "child.create" in actions
