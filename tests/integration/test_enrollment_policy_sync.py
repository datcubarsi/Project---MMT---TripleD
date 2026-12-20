"""Integration tests: Ghép đôi (Enrollment), Heartbeat, đồng bộ chính sách ký HMAC & thu hồi thiết bị."""
from __future__ import annotations

import httpx
import pytest

from ogk_agent.service import AgentRuntime
from ogk_agent.sync.client import DeviceRevokedError

pytestmark = pytest.mark.integration


def _setup_parent_and_child(base_url: str, email: str = "e2e_parent@openpact.app") -> tuple[httpx.Client, dict]:
    hc = httpx.Client(base_url=base_url, timeout=10.0)
    r_reg = hc.post("/auth/register", json={"email": email, "full_name": "Phụ huynh E2E", "password": "E2EPassword#2026"})
    assert r_reg.status_code == 201, r_reg.text
    r_log = hc.post("/auth/login", json={"email": email, "password": "E2EPassword#2026"})
    assert r_log.status_code == 200, r_log.text
    hc.headers["X-CSRF-Token"] = r_log.json()["csrf_token"]
    child = hc.post("/children", json={"display_name": "Minh Khôi"}).json()
    return hc, child


def test_e2e_enrollment_heartbeat_and_signed_policy_sync(live_server: str, make_agent_config):
    """Kịch bản 1: Phụ huynh tạo mã 8 ký tự -> Agent enroll -> sửa policy -> Heartbeat kéo & áp dụng policy HMAC."""
    parent_http, child = _setup_parent_and_child(live_server)
    try:
        enroll_code = parent_http.post("/enroll/code", json={"child_id": child["id"]}).json()["code"]
        assert len(enroll_code) == 8

        cfg = make_agent_config(server_url=live_server)
        runtime = AgentRuntime(cfg)
        try:
            creds = runtime.client.enroll_claim(enroll_code, device_name="Win11-Study-PC")
            assert creds.child_id == child["id"]
            assert len(creds.device_key) == 64

            # Nhịp tim đầu tiên nạp policy v1
            hb1 = runtime.heartbeat.beat_once()
            assert hb1 is not None and hb1["policy_version"] == 1
            assert runtime.policy.version == 1

            # Phụ huynh cập nhật policy v2: thêm tên miền chặn + app chặn
            upd = parent_http.put(
                f"/policy/children/{child['id']}",
                json={
                    "quota_weekday_min": 60,
                    "blocked_domains": ["distraction-game.test"],
                    "apps": [{"name": "calc.exe", "sha256": None}],
                },
            )
            assert upd.status_code == 200 and upd.json()["version"] == 2

            # Nhịp tim kế tiếp phát hiện lệch version -> kéo GET /policy/device -> kiểm HMAC -> cập nhật bộ lọc
            hb2 = runtime.heartbeat.beat_once()
            assert hb2 is not None and hb2["policy_version"] == 2
            assert runtime.policy.version == 2
            assert runtime.blocklist.evaluate("sub.distraction-game.test").action == "block"
            assert runtime.app_control.is_blocked("calc.exe", None)[0] is True

            # Xác minh thiết bị hiển thị ở Dashboard phụ huynh đã đồng bộ
            devices = parent_http.get("/enroll/devices").json()
            assert len(devices) == 1
            assert devices[0]["name"] == "Win11-Study-PC"
            assert devices[0]["last_seen_at"] is not None
            assert devices[0]["used_today_sec"] == 0
        finally:
            runtime.stop()
    finally:
        parent_http.close()


def test_e2e_token_rotation_and_device_revocation(live_server: str, make_agent_config):
    """Kịch bản 2: Xoay vòng refresh token dùng 1 lần, và thu hồi thiết bị khiến Agent xóa bí mật & dừng."""
    parent_http, child = _setup_parent_and_child(live_server, email="e2e_revoke@openpact.app")
    try:
        enroll_code = parent_http.post("/enroll/code", json={"child_id": child["id"]}).json()["code"]
        cfg = make_agent_config(server_url=live_server)
        runtime = AgentRuntime(cfg)
        try:
            old_creds = runtime.client.enroll_claim(enroll_code, device_name="Laptop-Khoi")
            new_creds = runtime.client.refresh_tokens()
            assert new_creds.access_token != old_creds.access_token
            assert new_creds.refresh_token != old_creds.refresh_token

            # Dùng lại refresh token cũ -> bị từ chối 401 (token rotation)
            with httpx.Client(base_url=live_server) as raw:
                replay = raw.post("/enroll/refresh", json={"refresh_token": old_creds.refresh_token})
                assert replay.status_code == 401

            # Phụ huynh gỡ thiết bị -> Agent mất quyền ngay lập tức
            rev = parent_http.delete(f"/enroll/devices/{new_creds.device_id}")
            assert rev.status_code == 204

            with pytest.raises(DeviceRevokedError):
                runtime.client.fetch_policy()

            # Heartbeat phát hiện bị gỡ -> tự gọi handle_revoked() xóa credentials & policy cache
            runtime.heartbeat.beat_once()
            assert runtime.revoked is True
            assert runtime.cred_store.load() is None
            assert runtime.cache.load_policy() is None
        finally:
            runtime.stop()
    finally:
        parent_http.close()
