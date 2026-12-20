"""Integration tests: Lệnh khẩn WebSocket (< 5s) và vòng đời Tiếng nói của trẻ NT3."""
from __future__ import annotations

import time

import httpx
import pytest

from ogk_agent.service import AgentRuntime

pytestmark = pytest.mark.integration


def _wait_until(predicate, timeout: float = 5.0, interval: float = 0.05) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return False


def test_e2e_websocket_urgent_commands_under_5_seconds(live_server: str, make_agent_config):
    """Kịch bản 3: Phụ huynh gửi lệnh khẩn lock/unlock/add_time qua WebSocket -> Agent thực thi & ack < 5 giây."""
    with httpx.Client(base_url=live_server, timeout=10.0) as parent_http:
        parent_http.post("/auth/register", json={
            "email": "ws_parent@openpact.app",
            "full_name": "WS Parent",
            "password": "WsPassword#2026",
        })
        login = parent_http.post("/auth/login", json={"email": "ws_parent@openpact.app", "password": "WsPassword#2026"}).json()
        parent_http.headers["X-CSRF-Token"] = login["csrf_token"]

        child = parent_http.post("/children", json={"display_name": "Gia Hân"}).json()
        code = parent_http.post("/enroll/code", json={"child_id": child["id"]}).json()["code"]

        cfg = make_agent_config(server_url=live_server, heartbeat_interval_sec=3600)
        runtime = AgentRuntime(cfg)
        creds = runtime.client.enroll_claim(code, device_name="PC-Han")
        runtime.start(start_ws=True, start_ipc=False)
        try:
            assert _wait_until(lambda: runtime.websocket.connected, timeout=5.0), "WebSocket không kết nối kịp"

            # 1. Lệnh khóa ngay (< 5 giây)
            t0 = time.monotonic()
            r_lock = parent_http.post("/commands", json={"device_id": creds.device_id, "type": "lock"})
            assert r_lock.status_code == 201 and r_lock.json()["pushed"] is True
            assert _wait_until(lambda: runtime.quota.get_status()["locked"] is True, timeout=4.5)
            assert (time.monotonic() - t0) < 5.0

            # 2. Lệnh mở khóa (< 5 giây)
            r_unlock = parent_http.post("/commands", json={"device_id": creds.device_id, "type": "unlock"})
            assert r_unlock.status_code == 201
            assert _wait_until(lambda: runtime.quota.get_status()["locked"] is False, timeout=4.5)

            # 3. Lệnh cộng 20 phút (< 5 giây) & kiểm tra trạng thái acked trên server
            r_add = parent_http.post("/commands", json={"device_id": creds.device_id, "type": "add_time", "minutes": 20})
            assert r_add.status_code == 201
            assert _wait_until(lambda: runtime.quota.get_status()["extra_time_sec"] == 1200, timeout=4.5)

            def _all_acked() -> bool:
                cmds = parent_http.get(f"/commands?device_id={creds.device_id}").json()
                return len(cmds) == 3 and all(c["status"] == "acked" for c in cmds)

            assert _wait_until(_all_acked, timeout=4.5)
        finally:
            runtime.stop()


def test_e2e_child_voice_more_time_and_false_block_loop(live_server: str, make_agent_config):
    """Kịch bản 4: Trẻ gửi 'Xin thêm giờ' & 'Chặn nhầm' -> Phụ huynh duyệt -> Policy & Quota tự cập nhật < 5s (NT3)."""
    with httpx.Client(base_url=live_server, timeout=10.0) as parent_http:
        parent_http.post("/auth/register", json={
            "email": "nt3_parent@openpact.app",
            "full_name": "NT3 Parent",
            "password": "Nt3Password#2026",
        })
        login = parent_http.post("/auth/login", json={"email": "nt3_parent@openpact.app", "password": "Nt3Password#2026"}).json()
        parent_http.headers["X-CSRF-Token"] = login["csrf_token"]

        child = parent_http.post("/children", json={"display_name": "Bé Bo"}).json()
        parent_http.put(f"/policy/children/{child['id']}", json={"blocked_domains": ["hocbai-nham.example"]})
        code = parent_http.post("/enroll/code", json={"child_id": child["id"]}).json()["code"]

        cfg = make_agent_config(server_url=live_server, heartbeat_interval_sec=3600)
        runtime = AgentRuntime(cfg)
        runtime.client.enroll_claim(code, device_name="PC-Bo")
        runtime.start(start_ws=True, start_ipc=False)
        try:
            assert _wait_until(lambda: runtime.websocket.connected, timeout=5.0)
            assert _wait_until(
                lambda: runtime.blocklist.evaluate("hocbai-nham.example").action == "block",
                timeout=5.0,
            )

            # Trẻ gửi 2 yêu cầu qua AgentRuntime
            req_fb = runtime.submit_child_request(
                req_type="false_block",
                subject="hocbai-nham.example",
                message="Đây là trang ôn bài của con ạ.",
            )
            req_mt = runtime.submit_child_request(
                req_type="more_time",
                minutes=15,
                message="Cho con xin thêm 15 phút làm nốt bài.",
            )

            # Phụ huynh duyệt cả 2 yêu cầu
            d1 = parent_http.post(
                f"/requests/{req_fb['id']}/decide",
                json={"decision": "approve", "note": "Bố đã mở lại trang học nhé."},
            )
            assert d1.status_code == 200
            d2 = parent_http.post(
                f"/requests/{req_mt['id']}/decide",
                json={"decision": "approve", "note": "Thêm 15 phút, học xong nhớ nghỉ mắt."},
            )
            assert d2.status_code == 200

            # Agent nhận policy_changed & add_time qua WebSocket và tự áp dụng ngay
            assert _wait_until(
                lambda: runtime.blocklist.evaluate("hocbai-nham.example").action == "allow",
                timeout=5.0,
            )
            assert _wait_until(
                lambda: runtime.quota.get_status()["extra_time_sec"] == 15 * 60,
                timeout=5.0,
            )

            mine = runtime.client.get_my_requests()
            assert len(mine) == 2
            assert all(r["status"] == "approved" and r["decision_note"] for r in mine)
        finally:
            runtime.stop()
