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


def test_e2e_age_group_range_sync_server_to_agent(live_server: str, make_agent_config):
    """Kịch bản 7: Tạo/đổi nhóm tuổi (6-8 -> 12-14 -> 15-17) -> đồng bộ hạn mức + preset web/app tới Agent."""
    parent_http, _child = _setup_parent_and_child(live_server, email="e2e_age@openpact.app")
    try:
        # 1. Tạo hồ sơ trẻ nhóm 6-8 tuổi (60p T2-T6, 120p T7-CN, chặn game + MXH + 18+, chặn app giải trí/game)
        c68 = parent_http.post("/children", json={"display_name": "Bé Tí", "age_group": "6-8"})
        assert c68.status_code == 201
        child68 = c68.json()
        assert child68["age_group"] == "6-8"
        assert child68["daily_limit_min"] == 60
        assert child68["quota_weekday_min"] == 60
        assert child68["quota_weekend_min"] == 120

        pol68 = parent_http.get(f"/policy/children/{child68['id']}").json()["data"]
        assert pol68["blocked_categories"] == ["social_media", "inappropriate", "games"]
        assert pol68["category_budgets_min"] == {"entertainment": 30}
        assert [a["name"] for a in pol68["apps"]] == ["discord.exe", "roblox.exe", "steam.exe"]

        # Thêm domain chặn tùy chỉnh để kiểm chứng được giữ nguyên khi đổi nhóm tuổi
        pol68["blocked_domains"] = ["custom-ban.example"]
        assert parent_http.put(f"/policy/children/{child68['id']}", json=pol68).status_code == 200

        code = parent_http.post("/enroll/code", json={"child_id": child68["id"]}).json()["code"]
        cfg = make_agent_config(server_url=live_server)
        runtime = AgentRuntime(cfg)
        try:
            runtime.client.enroll_claim(code, device_name="PC-BeTi")
            hb1 = runtime.heartbeat.beat_once()
            assert hb1 is not None
            assert runtime.policy.age_group == "6-8"
            assert runtime.policy.daily_limit_min == 60
            assert runtime.policy.data["quota_weekday_min"] == 60
            assert runtime.policy.data["blocked_categories"] == ["social_media", "inappropriate", "games"]
            assert [a["name"] for a in runtime.policy.data["apps"]] == ["discord.exe", "roblox.exe", "steam.exe"]
            assert runtime.policy.data["blocked_domains"] == ["custom-ban.example"]
            assert runtime.get_status_snapshot()["age_label"] == "6 – 8 tuổi"

            # 2. Đổi sang 12-14 (120p T2-T6, 180p T7-CN, game 45p, giải trí 60p, chặn sẵn steam.exe)
            p12 = parent_http.patch(f"/children/{child68['id']}", json={"age_group": "12-14"})
            assert p12.status_code == 200
            assert p12.json()["daily_limit_min"] == 120
            assert p12.json()["quota_weekday_min"] == 120
            assert p12.json()["quota_weekend_min"] == 180
            runtime.heartbeat.beat_once()
            assert runtime.policy.age_group == "12-14"
            assert runtime.policy.daily_limit_min == 120
            assert runtime.policy.data["quota_weekday_min"] == 120
            assert runtime.policy.data["blocked_categories"] == ["social_media", "inappropriate"]
            assert runtime.policy.data["category_budgets_min"] == {"games": 45, "entertainment": 60}
            assert [a["name"] for a in runtime.policy.data["apps"]] == ["steam.exe"]
            assert runtime.policy.data["blocked_domains"] == ["custom-ban.example"]

            # 3. Đổi sang 15-17 (150p T2-T6, 240p T7-CN, mở rộng có budget MXH 45p / game 60p / giải trí 90p, bỏ app blocklist mặc định)
            p15 = parent_http.patch(f"/children/{child68['id']}", json={"age_group": "15-17"})
            assert p15.status_code == 200
            assert p15.json()["daily_limit_min"] == 150
            assert p15.json()["quota_weekday_min"] == 150
            assert p15.json()["quota_weekend_min"] == 240
            runtime.heartbeat.beat_once()
            assert runtime.policy.age_group == "15-17"
            assert runtime.policy.daily_limit_min == 150
            assert runtime.policy.data["quota_weekday_min"] == 150
            assert runtime.policy.data["blocked_categories"] == ["inappropriate"]
            assert runtime.policy.data["category_budgets_min"] == {"social_media": 45, "games": 60, "entertainment": 90}
            assert runtime.policy.data["apps"] == []
            assert runtime.policy.data["blocked_domains"] == ["custom-ban.example"]
            assert runtime.get_transparency_snapshot()["age_label"] == "15 – 17 tuổi"

            # 4. Chỉnh quota riêng rồi gọi PATCH giữ nguyên age_group -> không bị reset đè cấu hình tùy chỉnh
            custom_pol = dict(runtime.policy.data)
            custom_pol["quota_weekday_min"] = 45
            assert parent_http.put(f"/policy/children/{child68['id']}", json=custom_pol).status_code == 200
            same_age = parent_http.patch(f"/children/{child68['id']}", json={"age_group": "15-17"})
            assert same_age.status_code == 200 and same_age.json()["quota_weekday_min"] == 45
        finally:
            runtime.stop()
    finally:
        parent_http.close()


def test_e2e_ws_reconnect_and_ipc_sync_age_group_15_17_to_6_8(live_server: str, make_agent_config):
    """Kịch bản 8: Đổi 15-17 -> 6-8 tự đồng bộ tức thời qua WS, khi nhấn Làm mới (POST /sync), và khi WS reconnect."""
    import time
    from tests.conftest import find_free_port

    def _wait_until(pred, timeout: float = 5.0) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if pred():
                return True
            time.sleep(0.05)
        return False

    parent_http, _child = _setup_parent_and_child(live_server, email="e2e_ws_age@openpact.app")
    try:
        ch = parent_http.post("/children", json={"display_name": "Minh Anh", "age_group": "15-17"}).json()
        code = parent_http.post("/enroll/code", json={"child_id": ch["id"]}).json()["code"]

        ipc_port = find_free_port()
        cfg = make_agent_config(server_url=live_server, heartbeat_interval_sec=3600, ipc_port=ipc_port)
        runtime = AgentRuntime(cfg)
        try:
            runtime.client.enroll_claim(code, device_name="PC-MinhAnh")
            runtime.start(start_ws=True, start_ipc=True)
            assert _wait_until(lambda: runtime.websocket.connected and runtime.policy.age_group == "15-17" and runtime.policy.version >= 1)
            assert runtime.quota.get_status()["base_limit_sec"] == runtime.policy.daily_quota_sec()

            # 1. Đổi 15-17 -> 6-8 khi WS đang mở -> Agent phải tự cập nhật < 5s (không chờ heartbeat 3600s)
            assert parent_http.patch(f"/children/{ch['id']}", json={"age_group": "6-8"}).status_code == 200
            assert _wait_until(
                lambda: runtime.policy.age_group == "6-8" and runtime.policy.daily_limit_min == 60,
                timeout=4.5,
            )
            assert runtime.quota.get_status()["base_limit_sec"] == runtime.policy.daily_quota_sec()

            # 2. Tạm ngắt WS rồi đổi 6-8 -> 12-14 -> gọi POST /sync (nút Làm mới trên Tray UI) kéo ngay về 12-14
            runtime.websocket.stop()
            assert parent_http.patch(f"/children/{ch['id']}", json={"age_group": "12-14"}).status_code == 200
            assert runtime.policy.age_group == "6-8"

            with httpx.Client(base_url=f"http://127.0.0.1:{ipc_port}", timeout=3.0) as ipc_http:
                sync_res = ipc_http.post("/sync", json={})
                assert sync_res.status_code == 200
                assert sync_res.json()["age_group"] == "12-14"
                assert sync_res.json()["daily_limit_min"] == 120

            # 3. Đổi tiếp 12-14 -> 6-8 khi WS vẫn tắt, rồi bật WS lại -> tự động sync phần lỡ trong lúc rớt mạng
            assert parent_http.patch(f"/children/{ch['id']}", json={"age_group": "6-8"}).status_code == 200
            runtime.websocket.start()
            assert _wait_until(
                lambda: runtime.websocket.connected and runtime.policy.age_group == "6-8" and runtime.policy.daily_limit_min == 60,
                timeout=5.0,
            )
        finally:
            runtime.stop()
    finally:
        parent_http.close()


def test_e2e_legal_uninstall_requires_parent_password(live_server: str, make_agent_config):
    """Quy trình gỡ cài đặt hợp pháp (F4): từ chối khi sai mật khẩu, thu hồi thiết bị và ghi audit khi đúng."""
    parent_http, child = _setup_parent_and_child(live_server, email="e2e_uninstall@openpact.app")
    try:
        code = parent_http.post("/enroll/code", json={"child_id": child["id"]}).json()["code"]
        cfg = make_agent_config(server_url=live_server, heartbeat_interval_sec=3600)
        runtime = AgentRuntime(cfg)
        try:
            creds = runtime.client.enroll_claim(code, device_name="PC-Uninstall")

            with pytest.raises(httpx.HTTPStatusError) as exc:
                runtime.client.uninstall_device("e2e_uninstall@openpact.app", "WrongPass#1")
            assert exc.value.response.status_code == 403

            ok = runtime.client.uninstall_device("e2e_uninstall@openpact.app", "E2EPassword#2026")
            assert ok["status"] == "uninstalled" and ok["device_id"] == creds.device_id

            with pytest.raises(DeviceRevokedError):
                runtime.client.fetch_policy()

            audits = parent_http.get(f"/audit/children/{child['id']}/rules").json()
            actions = {a["action"] for a in audits}
            assert {"device.uninstall_failed", "device.uninstall"} <= actions
        finally:
            runtime.stop()
    finally:
        parent_http.close()
