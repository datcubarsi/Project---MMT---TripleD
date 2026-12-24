"""Integration tests: Hàng đợi ngoại tuyến, báo cáo đối xứng NT5, DNS Proxy UDP/TCP thật và xóa sạch dữ liệu F3."""
from __future__ import annotations

import dns.message
import dns.query
import dns.rcode
import dns.rdatatype
import dns.rrset
import httpx
import pytest

from ogk_agent.service import AgentRuntime
from tests.conftest import find_free_port

pytestmark = pytest.mark.integration


def test_e2e_offline_event_queue_batch_idempotency_and_symmetric_reports(live_server: str, make_agent_config):
    """Kịch bản 5: Đệm sự kiện khi offline -> đồng bộ theo lô chống trùng -> Phụ huynh & Child-View thấy cùng số liệu (NT5)."""
    with httpx.Client(base_url=live_server, timeout=10.0) as parent_http, \
         httpx.Client(base_url=live_server, timeout=10.0) as child_http:

        parent_http.post("/auth/register", json={
            "email": "nt5_parent@openpact.app",
            "full_name": "NT5 Parent",
            "password": "Nt5Password#2026",
        })
        p_login = parent_http.post("/auth/login", json={"email": "nt5_parent@openpact.app", "password": "Nt5Password#2026"}).json()
        parent_http.headers["X-CSRF-Token"] = p_login["csrf_token"]

        child = parent_http.post("/children", json={"display_name": "Minh Khôi"}).json()
        parent_http.post(
            f"/children/{child['id']}/view-account",
            json={"email": "khoi_nt5@openpact.app", "password": "KhoiNt5Pass#2026"},
        )
        c_login = child_http.post("/auth/login", json={"email": "khoi_nt5@openpact.app", "password": "KhoiNt5Pass#2026"}).json()
        assert c_login["user"]["role"] == "child-view"

        code = parent_http.post("/enroll/code", json={"child_id": child["id"]}).json()["code"]

        # Tạo runtime và enroll xong thì giả lập mất mạng bằng URL không tồn tại khi enqueue offline
        cfg = make_agent_config(server_url=live_server)
        rt_online = AgentRuntime(cfg)
        rt_online.client.enroll_claim(code, device_name="PC-Khoi")
        rt_online.stop()

        # Giả lập chạy trong lúc mất mạng bằng transport ném ConnectError
        class _OfflineTransport(httpx.BaseTransport):
            def handle_request(self, request: httpx.Request) -> httpx.Response:
                raise httpx.ConnectError("Simulated network outage", request=request)

        rt_offline = AgentRuntime(cfg, http_transport=_OfflineTransport())
        try:
            rt_offline.event_queue.enqueue("app_start", "olm_app.exe", duration_sec=0)
            rt_offline.event_queue.enqueue("app_stop", "olm_app.exe", duration_sec=600)
            rt_offline.event_queue.enqueue("domain_query", "olm.vn", duration_sec=0)
            rt_offline.event_queue.enqueue("blocked_domain", "tiktok.com", duration_sec=0)
            assert rt_offline.cache.pending_event_count() == 4
            assert rt_offline.event_queue.flush_once() is None  # offline không xóa hàng đợi
            assert rt_offline.cache.pending_event_count() == 4
            saved_batch = [payload for _, payload in rt_offline.cache.peek_events(10)]
        finally:
            rt_offline.stop()

        # Khi có mạng trở lại -> flush toàn bộ lên live_server
        cfg_back = make_agent_config(server_url=live_server)
        rt_back = AgentRuntime(cfg_back)
        try:
            flushed = rt_back.event_queue.flush_all()
            assert flushed == 4
            assert rt_back.cache.pending_event_count() == 0

            # Gửi lại đúng lô cũ -> server phát hiện trùng lặp (idempotency), không cộng đúp
            replay = rt_back.client.send_events_batch(saved_batch)
            assert replay == {"accepted": 0, "duplicates": 4, "rejected": 0}
        finally:
            rt_back.stop()

        # Kiểm tra minh bạch hai chiều NT5: Parent và Child-View nhận cùng số liệu báo cáo
        rep_parent = parent_http.get(f"/reports/children/{child['id']}/summary").json()
        rep_child = child_http.get(f"/reports/children/{child['id']}/summary").json()
        for key in ("daily", "total_minutes", "top_apps", "top_domains", "blocks"):
            assert rep_parent[key] == rep_child[key]
        assert rep_parent["total_minutes"] == 10.0
        assert rep_parent["blocks"]["domains"] == 1

        # Kiểm tra AuditLog: Parent thấy IP, Child-View không thấy IP
        aud_parent = parent_http.get(f"/audit/children/{child['id']}/rules").json()
        aud_child = child_http.get(f"/audit/children/{child['id']}/rules").json()
        assert len(aud_parent) == len(aud_child) >= 1
        assert "ip" in aud_parent[0]
        assert "ip" not in aud_child[0]

        # Xuất CSV và PDF
        assert parent_http.get(f"/reports/children/{child['id']}/export.csv").status_code == 200
        pdf_res = parent_http.get(f"/reports/children/{child['id']}/export.pdf")
        assert pdf_res.status_code == 200 and pdf_res.content.startswith(b"%PDF-")


def test_e2e_live_dns_proxy_udp_tcp_and_child_data_wipe(live_server: str, make_agent_config):
    """Kịch bản 6: Truy vấn UDP & TCP tới LocalDNSProxy thật -> đẩy sự kiện lên server -> Xóa toàn bộ dữ liệu trẻ (F2, F3)."""
    with httpx.Client(base_url=live_server, timeout=10.0) as parent_http:
        parent_http.post("/auth/register", json={
            "email": "dns_wipe@openpact.app",
            "full_name": "DNS Parent",
            "password": "DnsPassword#2026",
        })
        login = parent_http.post("/auth/login", json={"email": "dns_wipe@openpact.app", "password": "DnsPassword#2026"}).json()
        parent_http.headers["X-CSRF-Token"] = login["csrf_token"]
        child = parent_http.post("/children", json={"display_name": "Gia Hân"}).json()
        code = parent_http.post("/enroll/code", json={"child_id": child["id"]}).json()["code"]

        dns_port = find_free_port()
        cfg = make_agent_config(server_url=live_server, enable_dns_proxy=True, dns_port=dns_port)
        runtime = AgentRuntime(cfg)
        runtime.client.enroll_claim(code, device_name="PC-DNS")

        # Cô lập upstream DNS khỏi internet thật
        def fake_upstream(req: dns.message.Message) -> bytes:
            r = dns.message.make_response(req)
            r.set_rcode(dns.rcode.NOERROR)
            r.answer.append(dns.rrset.from_text(req.question[0].name, 60, "IN", "A", "203.0.113.10"))
            return r.to_wire()

        runtime.dns_proxy._forward_upstream = fake_upstream
        runtime.safesearch._resolve_target_ips = lambda target, rdtype: ["216.239.38.120"] if rdtype == dns.rdatatype.A else []

        runtime.start(start_ws=False, start_ipc=False)
        try:
            # 1. UDP query tới miền mạng xã hội bị chặn -> NXDOMAIN
            r1 = dns.query.udp(dns.message.make_query("tiktok.com", dns.rdatatype.A), "127.0.0.1", port=dns_port, timeout=2.0)
            assert r1.rcode() == dns.rcode.NXDOMAIN

            # 2. TCP query tới DoH canary -> NXDOMAIN
            r2 = dns.query.tcp(dns.message.make_query("use-application-dns.net", dns.rdatatype.A), "127.0.0.1", port=dns_port, timeout=2.0)
            assert r2.rcode() == dns.rcode.NXDOMAIN

            # 3. UDP query tới Google -> SafeSearch CNAME
            r3 = dns.query.udp(dns.message.make_query("www.google.com", dns.rdatatype.A), "127.0.0.1", port=dns_port, timeout=2.0)
            assert r3.rcode() == dns.rcode.NOERROR
            assert any("forcesafesearch.google.com." in rr.to_text() for rr in r3.answer)

            # 4. UDP query tới miền NT6 tongdai111.vn -> NOERROR
            r4 = dns.query.udp(dns.message.make_query("tongdai111.vn", dns.rdatatype.A), "127.0.0.1", port=dns_port, timeout=2.0)
            assert r4.rcode() == dns.rcode.NOERROR

            # Đẩy sự kiện lên server và kiểm tra báo cáo
            assert runtime.event_queue.flush_all() >= 3
            rep_before = parent_http.get(f"/reports/children/{child['id']}/summary").json()
            assert rep_before["blocks"]["domains"] >= 2
            assert any(d["name"] == "tongdai111.vn" for d in rep_before["top_domains"])

            # Phụ huynh bấm 'Xóa toàn bộ dữ liệu của con tôi'
            wipe = parent_http.delete(f"/reports/children/{child['id']}/data")
            assert wipe.status_code == 200
            assert wipe.json()["deleted"]["events"] >= 3

            rep_after = parent_http.get(f"/reports/children/{child['id']}/summary").json()
            assert rep_after["blocks"]["total"] == 0
            assert rep_after["top_domains"] == []

            # AuditLog vẫn lưu vết hành động data.delete_all
            aud = parent_http.get(f"/audit/children/{child['id']}/rules").json()
            assert any(a["action"] == "data.delete_all" for a in aud)
        finally:
            runtime.stop()


def test_e2e_purge_cache_via_websocket_and_offline_heartbeat(live_server: str, make_agent_config):
    """Lệnh Xóa toàn bộ dữ liệu con (F3) xóa sạch bộ đệm cục bộ trên Agent qua WS và qua heartbeat khi từng offline."""
    import time

    def _wait_until(pred, timeout: float = 5.0) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if pred():
                return True
            time.sleep(0.05)
        return False

    with httpx.Client(base_url=live_server, timeout=10.0) as parent_http:
        parent_http.post("/auth/register", json={
            "email": "purge_e2e@openpact.app",
            "full_name": "Purge Parent",
            "password": "PurgePassword#2026",
        })
        login = parent_http.post("/auth/login", json={"email": "purge_e2e@openpact.app", "password": "PurgePassword#2026"}).json()
        parent_http.headers["X-CSRF-Token"] = login["csrf_token"]

        child = parent_http.post("/children", json={"display_name": "Minh An"}).json()
        code = parent_http.post("/enroll/code", json={"child_id": child["id"]}).json()["code"]

        cfg = make_agent_config(server_url=live_server, heartbeat_interval_sec=3600)
        runtime = AgentRuntime(cfg)
        runtime.client.enroll_claim(code, device_name="PC-Purge")
        runtime.start(start_ws=True, start_ipc=False)
        try:
            assert _wait_until(lambda: runtime.websocket.connected, timeout=5.0)

            # 1. Xóa qua WebSocket realtime
            runtime.cache.record_block("domain", "tiktok.com", "Mạng xã hội · Phụ huynh")
            runtime.event_queue.enqueue("blocked_domain", "tiktok.com")
            assert runtime.cache.pending_event_count() >= 1 and len(runtime.cache.list_recent_blocks()) >= 1

            assert parent_http.delete(f"/reports/children/{child['id']}/data").status_code == 200
            assert _wait_until(
                lambda: runtime.cache.pending_event_count() == 0 and len(runtime.cache.list_recent_blocks()) == 0,
                timeout=4.5,
            )

            # 2. Tắt WS, giả lập Agent từng offline -> xóa lại trên server -> heartbeat kéo purge_before về dọn sạch
            runtime.websocket.stop()
            time.sleep(0.02)
            runtime.cache.record_block("app", "game.exe", "Ứng dụng bị chặn · Phụ huynh")
            runtime.event_queue.enqueue("blocked_app", "game.exe")
            assert runtime.cache.pending_event_count() >= 1 and len(runtime.cache.list_recent_blocks()) >= 1

            assert parent_http.delete(f"/reports/children/{child['id']}/data").status_code == 200
            assert runtime.heartbeat.beat_once() is not None
            assert runtime.cache.pending_event_count() == 0
            assert runtime.cache.list_recent_blocks() == []
        finally:
            runtime.stop()
