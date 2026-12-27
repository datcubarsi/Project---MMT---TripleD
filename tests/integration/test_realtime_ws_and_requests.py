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


def test_e2e_reward_task_sync_between_server_and_agent(live_server: str, make_agent_config):
    """Kịch bản F1: Phụ huynh giao nhiệm vụ -> Agent nhận thông báo WS & thấy qua IPC ->
    Trẻ báo hoàn thành từ Agent -> Phụ huynh xác nhận -> Agent tự động nhận +20 phút (< 5s)."""
    from tests.conftest import find_free_port

    with httpx.Client(base_url=live_server, timeout=10.0) as parent_http:
        parent_http.post("/auth/register", json={
            "email": "task_parent@openpact.app",
            "full_name": "Task Parent",
            "password": "SecurePass#2026!",
        })
        login = parent_http.post(
            "/auth/login",
            json={"email": "task_parent@openpact.app", "password": "SecurePass#2026!"},
        ).json()
        parent_http.headers["X-CSRF-Token"] = login["csrf_token"]

        child = parent_http.post("/children", json={"display_name": "Bé Na"}).json()
        code = parent_http.post("/enroll/code", json={"child_id": child["id"]}).json()["code"]

        ipc_port = find_free_port()
        cfg = make_agent_config(server_url=live_server, heartbeat_interval_sec=3600, ipc_port=ipc_port)
        runtime = AgentRuntime(cfg)
        runtime.client.enroll_claim(code, device_name="PC-Na")
        runtime.start(start_ws=True, start_ipc=True)
        try:
            assert _wait_until(lambda: runtime.websocket.connected, timeout=5.0)

            # 1. Phụ huynh giao nhiệm vụ -> Agent nhận thông báo WS ngay lập tức
            created = parent_http.post(
                f"/tasks/children/{child['id']}",
                json={"title": "Làm xong phiếu bài tập Tiếng Anh", "reward_minutes": 20},
            )
            assert created.status_code == 201
            task_id = created.json()["id"]
            assert created.json()["devices_notified"] == 1

            notifs_collected: list[dict] = []

            def _got_assign_notif() -> bool:
                notifs_collected.extend(runtime.drain_notifications())
                return any("giao nhiệm vụ mới" in n["title"].lower() for n in notifs_collected)

            assert _wait_until(_got_assign_notif, timeout=4.5)

            # 2. Tray UI của Agent đọc danh sách nhiệm vụ và bấm hoàn thành qua Local IPC
            with httpx.Client(base_url=f"http://127.0.0.1:{ipc_port}", timeout=5.0) as ipc_http:
                ipc_tasks = ipc_http.get("/tasks")
                assert ipc_tasks.status_code == 200
                items = ipc_tasks.json()["items"]
                assert len(items) == 1 and items[0]["id"] == task_id and items[0]["status"] == "assigned"

                comp = ipc_http.post(
                    f"/tasks/{task_id}/complete",
                    json={"child_note": "Con làm xong hết rồi ạ!"},
                )
                assert comp.status_code == 200
                assert comp.json()["status"] == "completed_pending"

            # 3. Phụ huynh xác nhận thưởng -> Agent tự cộng +20 phút (1200s) qua WebSocket
            decided = parent_http.post(f"/tasks/{task_id}/decide", json={"decision": "approved"})
            assert decided.status_code == 200 and decided.json()["status"] == "rewarded"

            assert _wait_until(lambda: runtime.quota.get_status()["extra_time_sec"] == 20 * 60, timeout=4.5)

            # 4. Kiểm tra lại qua API của Agent & Audit log trên server
            mine = runtime.client.get_my_tasks()
            assert len(mine) == 1 and mine[0]["status"] == "rewarded"

            audits = parent_http.get(f"/audit/children/{child['id']}/rules").json()
            assert {"task.create", "task.complete", "task.decided"} <= {a["action"] for a in audits}
        finally:
            runtime.stop()


def test_e2e_parent_pause_nt1_startup_and_nt4_block_explanation(live_server: str, make_agent_config):
    """Kiểm tra NT1 (thông báo khởi động), NT4 (lý do + người đặt luật khi chặn) và F4 (Tạm nghỉ 2h đồng bộ WS)."""
    with httpx.Client(base_url=live_server, timeout=10.0) as parent_http:
        parent_http.post("/auth/register", json={
            "email": "pause_nt4_parent@openpact.app",
            "full_name": "Pause Parent",
            "password": "PausePass#2026!",
        })
        login = parent_http.post(
            "/auth/login",
            json={"email": "pause_nt4_parent@openpact.app", "password": "PausePass#2026!"},
        ).json()
        parent_http.headers["X-CSRF-Token"] = login["csrf_token"]

        child = parent_http.post("/children", json={"display_name": "Bé An", "age_group": "9-11"}).json()
        code = parent_http.post("/enroll/code", json={"child_id": child["id"]}).json()["code"]

        cfg = make_agent_config(server_url=live_server, heartbeat_interval_sec=3600)
        runtime = AgentRuntime(cfg)
        runtime.client.enroll_claim(code, device_name="PC-An")
        runtime.start(start_ws=True, start_ipc=False)
        try:
            # NT1: thông báo minh bạch khi khởi động
            startup_notifs = runtime.drain_notifications()
            assert any("đang hoạt động" in n["title"].lower() for n in startup_notifs)

            assert _wait_until(lambda: runtime.websocket.connected, timeout=5.0)
            assert _wait_until(lambda: runtime.policy.version >= 1, timeout=4.5)

            # NT4: khi chặn web hoặc app, thông báo & recent_blocks nêu rõ lý do + người đặt luật
            runtime.dns_proxy._on_domain_blocked("tiktok.com", runtime.blocklist.evaluate("tiktok.com"))
            runtime.app_control._on_blocked("badgame.exe", "blocked_app_sha256")
            blk_notifs = runtime.drain_notifications()
            assert any("Người đặt luật" in n["body"] and "tiktok.com" in n["body"] for n in blk_notifs)
            assert any("Người đặt luật" in n["body"] and "danh sách chặn" in n["body"] for n in blk_notifs)
            blocks = runtime.cache.list_recent_blocks(limit=10)
            assert any(b["subject"] == "tiktok.com" and "Phụ huynh" in b["reason"] for b in blocks)
            assert any(b["subject"] == "badgame.exe" and "Phụ huynh" in b["reason"] for b in blocks)

            # F4: Phụ huynh bấm Tạm nghỉ 2h -> Agent tắt chặn qua WebSocket < 5s
            assert parent_http.post(f"/policy/children/{child['id']}/pause?hours=2").status_code == 200
            assert _wait_until(
                lambda: runtime.policy.is_paused and runtime.dns_proxy._paused and runtime.app_control._paused,
                timeout=4.5,
            )
            assert runtime.app_control.is_blocked("roblox.exe", None) == (False, "parent_paused")

            # Tắt tạm nghỉ -> bật lại quy tắc kiểm soát
            assert parent_http.post(f"/policy/children/{child['id']}/pause?hours=0").status_code == 200
            assert _wait_until(
                lambda: (not runtime.policy.is_paused) and (not runtime.dns_proxy._paused) and (not runtime.app_control._paused),
                timeout=4.5,
            )
        finally:
            runtime.stop()


def test_e2e_tray_loss_auto_suspends_reports_parent_and_resumes_on_restore(live_server: str, make_agent_config):
    """Mất icon/tín hiệu Tray quá ngưỡng -> tự tạm dừng giám sát, gọi Backend API ghi AuditLog + báo Dashboard; chỉ chạy lại khi icon trở lại."""
    from tests.conftest import find_free_port

    with httpx.Client(base_url=live_server, timeout=10.0) as parent_http:
        parent_http.post("/auth/register", json={
            "email": "tray_wd_parent@openpact.app",
            "full_name": "Watchdog Parent",
            "password": "WatchdogPass#2026!",
        })
        login = parent_http.post(
            "/auth/login",
            json={"email": "tray_wd_parent@openpact.app", "password": "WatchdogPass#2026!"},
        ).json()
        parent_http.headers["X-CSRF-Token"] = login["csrf_token"]

        child = parent_http.post("/children", json={"display_name": "Minh Khôi", "age_group": "9-11"}).json()
        code = parent_http.post("/enroll/code", json={"child_id": child["id"]}).json()["code"]

        ipc_port = find_free_port()
        cfg = make_agent_config(server_url=live_server, heartbeat_interval_sec=3600, ipc_port=ipc_port)
        cfg.tray_watchdog_timeout_sec = 5.0
        runtime = AgentRuntime(cfg)
        creds = runtime.client.enroll_claim(code, device_name="PC-Watchdog")
        runtime.start(start_ws=True, start_ipc=True)
        try:
            with httpx.Client(base_url=f"http://127.0.0.1:{ipc_port}", timeout=5.0) as ipc_http:
                # 1. Tray UI kết nối & báo biểu tượng đang hiển thị
                assert ipc_http.post("/tray/heartbeat", json={"visible": True}).status_code == 200
                assert runtime.monitoring_suspended is False

                # 2. Lỗi tạo icon hoặc mất tín hiệu quá ngưỡng -> tự tạm dừng giám sát & gọi POST /devices/tray-status
                assert ipc_http.post("/tray/heartbeat", json={"visible": False, "error": "tray_icon_error"}).status_code == 200
                assert runtime.monitoring_suspended is True
                assert runtime.dns_proxy._paused is True
                assert runtime.app_control._paused is True
                assert runtime.quota.external_pause is True

                # Kiểm tra Backend API /devices, /audit/children/{id}/rules và Dashboard /parent/overview đều ghi nhận & báo phụ huynh
                devs = parent_http.get("/enroll/devices").json()
                target_dev = next(d for d in devs if d["id"] == creds.device_id)
                assert target_dev["tray_visible"] is False
                assert target_dev["monitoring_paused_reason"] == "tray_icon_error"

                audits = parent_http.get(f"/audit/children/{child['id']}/rules").json()
                assert any(a["action"] == "device.tray_lost" for a in audits)

                ov = parent_http.get(f"/parent/overview?child_id={child['id']}")
                assert ov.status_code == 200 and "Tạm dừng giám sát" in ov.text and "tự tạm dừng giám sát" in ov.text

                # 3. Biểu tượng Tray hiển thị trở lại -> tự chạy lại giám sát & báo device.tray_restored
                assert ipc_http.post("/tray/heartbeat", json={"visible": True}).status_code == 200
                assert runtime.monitoring_suspended is False
                assert runtime.dns_proxy._paused is False
                assert runtime.app_control._paused is False
                assert runtime.quota.external_pause is False

                devs2 = parent_http.get("/enroll/devices").json()
                target_dev2 = next(d for d in devs2 if d["id"] == creds.device_id)
                assert target_dev2["tray_visible"] is True
                assert target_dev2["monitoring_paused_reason"] is None

                audits2 = parent_http.get(f"/audit/children/{child['id']}/rules").json()
                assert any(a["action"] == "device.tray_restored" for a in audits2)
        finally:
            runtime.stop()


def test_e2e_facebook_false_block_accept_then_custom_block_domain(live_server: str, make_agent_config):
    """OGK cấm facebook.com -> Con xin mở -> Phụ huynh accept -> truy cập được -> Thêm mục chặn riêng -> bị chặn lại ngay."""
    import dns.message
    import dns.rcode
    import dns.rdatatype
    import dns.rrset

    with httpx.Client(base_url=live_server, timeout=10.0) as parent_http:
        parent_http.post("/auth/register", json={
            "email": "fb_parent@openpact.app",
            "full_name": "FB Parent",
            "password": "FbPassword#2026",
        })
        login = parent_http.post("/auth/login", json={"email": "fb_parent@openpact.app", "password": "FbPassword#2026"}).json()
        parent_http.headers["X-CSRF-Token"] = login["csrf_token"]

        child = parent_http.post("/children", json={"display_name": "Bé Na", "age_group": "9-11"}).json()
        code = parent_http.post("/enroll/code", json={"child_id": child["id"]}).json()["code"]

        cfg = make_agent_config(server_url=live_server, heartbeat_interval_sec=3600)
        runtime = AgentRuntime(cfg)

        def fake_upstream(req: dns.message.Message) -> bytes:
            r = dns.message.make_response(req)
            r.set_rcode(dns.rcode.NOERROR)
            r.answer.append(dns.rrset.from_text(req.question[0].name, 60, "IN", "A", "157.240.1.35"))
            return r.to_wire()

        runtime.dns_proxy._forward_upstream = fake_upstream
        runtime.client.enroll_claim(code, device_name="PC-Na")
        runtime.start(start_ws=True, start_ipc=False)
        try:
            assert _wait_until(lambda: runtime.websocket.connected, timeout=5.0)

            # 1. Mặc định 9-11 chặn social_media -> facebook.com & www.facebook.com bị chặn
            assert _wait_until(lambda: runtime.blocklist.evaluate("facebook.com").action == "block", timeout=5.0)
            q_www_fb = dns.message.make_query("www.facebook.com", dns.rdatatype.A)
            r_blocked = dns.message.from_wire(runtime.dns_proxy.handle_wire_query(q_www_fb.to_wire()))
            assert r_blocked.rcode() == dns.rcode.NXDOMAIN

            # 2. Con gửi yêu cầu mở facebook.com -> Phụ huynh accept -> truy cập được
            req_fb = runtime.submit_child_request(
                req_type="false_block",
                subject="facebook.com",
                message="Cho con mở facebook.com để lấy bài tập nhóm ạ.",
            )
            dec = parent_http.post(
                f"/requests/{req_fb['id']}/decide",
                json={"decision": "approve", "note": "Đồng ý mở facebook.com"},
            )
            assert dec.status_code == 200

            assert _wait_until(lambda: runtime.blocklist.evaluate("facebook.com").action == "allow", timeout=5.0)
            q_fb = dns.message.make_query("facebook.com", dns.rdatatype.A)
            r_ok1 = dns.message.from_wire(runtime.dns_proxy.handle_wire_query(q_fb.to_wire()))
            r_ok2 = dns.message.from_wire(runtime.dns_proxy.handle_wire_query(q_www_fb.to_wire()))
            assert r_ok1.rcode() == dns.rcode.NOERROR
            assert r_ok2.rcode() == dns.rcode.NOERROR
            assert len(runtime.dns_proxy._resp_cache) > 0

            # 3. Phụ huynh thêm facebook.com và custom-block.example vào mục chặn riêng -> chặn lại ngay + xóa cache DNS
            blk1 = parent_http.post(f"/policy/children/{child['id']}/domains/block", json={"domain": "facebook.com"})
            assert blk1.status_code == 200
            assert "facebook.com" in blk1.json()["data"]["blocked_domains"]
            assert "facebook.com" not in blk1.json()["data"]["allowed_domains"]

            blk2 = parent_http.post(f"/policy/children/{child['id']}/domains/block", json={"domain": "custom-block.example"})
            assert blk2.status_code == 200

            assert _wait_until(
                lambda: runtime.blocklist.evaluate("facebook.com").action == "block"
                and runtime.blocklist.evaluate("custom-block.example").action == "block",
                timeout=5.0,
            )
            assert len(runtime.dns_proxy._resp_cache) == 0

            r_reblk1 = dns.message.from_wire(runtime.dns_proxy.handle_wire_query(q_fb.to_wire()))
            r_reblk2 = dns.message.from_wire(runtime.dns_proxy.handle_wire_query(q_www_fb.to_wire()))
            q_custom = dns.message.make_query("custom-block.example", dns.rdatatype.A)
            r_custom = dns.message.from_wire(runtime.dns_proxy.handle_wire_query(q_custom.to_wire()))
            assert r_reblk1.rcode() == dns.rcode.NXDOMAIN
            assert r_reblk2.rcode() == dns.rcode.NXDOMAIN
            assert r_custom.rcode() == dns.rcode.NXDOMAIN

            # 4. Thêm sub.example.com -> chặn thêm gốc example.com và toàn bộ subdomain; xóa đi -> truy cập lại được
            r_sub = parent_http.post(
                f"/policy/children/{child['id']}/domains/block",
                json={"domain": "sub.example.com"},
            )
            assert r_sub.status_code == 200
            assert _wait_until(lambda: runtime.blocklist.evaluate("example.com").action == "block", timeout=5.0)
            for host in ("example.com", "sub.example.com", "other.example.com"):
                q = dns.message.make_query(host, dns.rdatatype.A)
                assert dns.message.from_wire(runtime.dns_proxy.handle_wire_query(q.to_wire())).rcode() == dns.rcode.NXDOMAIN

            r_unblk = parent_http.delete(
                f"/policy/children/{child['id']}/domains/block?domain=example.com"
            )
            assert r_unblk.status_code == 200
            assert _wait_until(lambda: runtime.blocklist.evaluate("example.com").action == "allow", timeout=5.0)
            for host in ("example.com", "sub.example.com", "other.example.com"):
                q = dns.message.make_query(host, dns.rdatatype.A)
                assert dns.message.from_wire(runtime.dns_proxy.handle_wire_query(q.to_wire())).rcode() == dns.rcode.NOERROR
        finally:
            runtime.stop()
