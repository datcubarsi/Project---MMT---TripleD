"""Unit tests cho Dashboard SSR (Parent/Child UI), Local IPC và Tray UI (NT1, NT3, NT5)."""
from __future__ import annotations

import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import app
from ogk_agent.service import AgentRuntime, _LocalIPCServer
from ogk_agent.tray_ui.transparency import format_duration, format_schedule_row
from ogk_agent.tray_ui.tray import _make_shield_icon
from tests.conftest import find_free_port

pytestmark = pytest.mark.unit


def test_dashboard_auth_and_parent_pages_render_cleanly(parent_client: TestClient):
    """Các trang giao diện phụ huynh và file CSS theme (dark/light) render HTTP 200 sạch sẽ."""
    with TestClient(app) as anon:
        root_res = anon.get("/", follow_redirects=False)
        assert root_res.status_code == 303 and root_res.headers["location"] == "/login"

        login_res = anon.get("/login")
        assert login_res.status_code == 200
        assert "OpenGuard Kids" in login_res.text

        css_res = anon.get("/static/css/openpact.css")
        assert css_res.status_code == 200

    child = parent_client.post("/children", json={"display_name": "Minh Khôi"}).json()
    ov_res = parent_client.get("/parent/overview")
    assert ov_res.status_code == 200
    assert "OpenGuard Kids" in ov_res.text
    # Cả nút con trên thanh family bar lẫn thẻ con dưới "Nhịp số gia đình hôm nay" cùng trỏ về 1 chỗ
    target_href = f'/parent/overview?child_id={child["id"]}'
    assert f'href="{target_href}"' in ov_res.text
    assert f'data-family-child-link="{child["id"]}"' in ov_res.text
    assert f'data-child-card-link="{child["id"]}"' in ov_res.text

    for path in (
        target_href,
        f"/parent/rules?child_id={child['id']}",
        f"/parent/reports?child_id={child['id']}",
        f"/parent/pact?child_id={child['id']}",
    ):
        res = parent_client.get(path)
        assert res.status_code == 200, f"{path} returned {res.status_code}"
        assert "OpenGuard Kids" in res.text
        if path == target_href:
            assert "Thiết bị đã ghép nối" in res.text


def test_dashboard_child_view_pages_and_web_request_validation(parent_client: TestClient):
    """Tài khoản child-view xem được đủ 4 trang trẻ, lưu reflection và gửi yêu cầu hợp lệ (NT1, NT3, NT5)."""
    child = parent_client.post("/children", json={"display_name": "Gia Hân"}).json()
    code = parent_client.post("/enroll/code", json={"child_id": child["id"]}).json()["code"]
    parent_client.post("/enroll/claim", json={"code": code, "fingerprint": "fp-web-req-1", "device_name": "PC-Han"})
    parent_client.post(
        f"/children/{child['id']}/view-account",
        json={"email": "han_view@openpact.app", "password": "HanView#2026"},
    )

    with TestClient(app) as child_tc:
        login = child_tc.post("/auth/login", json={"email": "han_view@openpact.app", "password": "HanView#2026"})
        assert login.status_code == 200
        csrf = login.json()["csrf_token"]

        for path in ("/child/focus", "/child/requests", "/child/transparency", "/child/journal"):
            res = child_tc.get(path)
            assert res.status_code == 200, f"{path} returned {res.status_code}"

        # Tài khoản trẻ vào trang phụ huynh bị chuyển hướng về /login
        redir = child_tc.get("/parent/overview", follow_redirects=False)
        assert redir.status_code == 303 and redir.headers["location"] == "/login"

        # Lưu self-reflection
        refl = child_tc.post(
            "/child/reflection",
            data={"mood": "vui", "note": "Hôm nay con học xong bài sớm."},
            follow_redirects=False,
        )
        assert refl.status_code == 303 and refl.headers["location"] == "/child/journal"

        # Từ chối URL đầy đủ khi báo chặn nhầm, chấp nhận tên miền hợp lệ
        bad_req = child_tc.post(
            f"/requests/children/{child['id']}",
            headers={"X-CSRF-Token": csrf},
            json={"type": "false_block", "subject": "https://scratch.mit.edu/projects/1"},
        )
        assert bad_req.status_code == 422

        ok_req = child_tc.post(
            f"/requests/children/{child['id']}",
            headers={"X-CSRF-Token": csrf},
            json={"type": "false_block", "subject": "scratch.mit.edu", "message": "Trang học lập trình"},
        )
        assert ok_req.status_code == 201
        assert ok_req.json()["status"] == "pending"


def test_tray_ui_helpers_and_local_ipc_server(make_agent_config):
    """Kiểm tra helper định dạng giao diện trẻ, vẽ icon khiên và Local IPC `/status`, `/policy`, `/notifications`."""
    assert format_duration(3720) == "1g 02p"
    assert format_duration(300) == "5p"
    row = "".join("1" if 14 <= i < 42 else "0" for i in range(48))
    assert format_schedule_row(row) == "07:00–21:00"

    icon_img = _make_shield_icon("#16a34a")
    assert icon_img.size == (64, 64) and icon_img.mode == "RGBA"

    ipc_port = find_free_port()
    cfg = make_agent_config()
    rt = AgentRuntime(cfg)
    ipc = _LocalIPCServer(rt, "127.0.0.1", ipc_port)
    assert ipc.start() is True
    try:
        with httpx.Client(base_url=f"http://127.0.0.1:{ipc_port}", timeout=3.0) as hc:
            st = hc.get("/status")
            assert st.status_code == 200
            st_json = st.json()
            assert "quota" in st_json
            assert st_json["age_group"] == "9-11" and st_json["daily_limit_min"] == 90

            pol = hc.get("/policy")
            assert pol.status_code == 200
            pol_json = pol.json()
            assert "data" in pol_json and "recent_blocks" in pol_json
            assert pol_json["age_group"] == "9-11" and pol_json["daily_limit_min"] == 90
            assert "quota_weekday_min" in pol_json["data"]

            rt.push_notification("Nhắc nghỉ mắt", "Nghỉ 20 giây nhé")
            notifs = hc.get("/notifications")
            assert notifs.status_code == 200
            assert len(notifs.json()["items"]) == 1

            tasks_res = hc.get("/tasks")
            assert tasks_res.status_code == 200 and tasks_res.json() == {"items": []}

            sync_res = hc.post("/sync", json={})
            assert sync_res.status_code == 200
            sync_json = sync_res.json()
            assert sync_json["age_group"] == "9-11" and sync_json["daily_limit_min"] == 90
    finally:
        ipc.stop()
        rt.stop()


def test_reward_tasks_dashboard_audit_and_rbac(parent_client: TestClient):
    """Kiểm tra trọn vòng đời Nhiệm vụ thưởng giờ trên Dashboard SSR, DB, Audit và phân quyền RBAC/IDOR."""
    child = parent_client.post("/children", json={"display_name": "Tuấn Kiệt"}).json()
    parent_client.post(
        f"/children/{child['id']}/view-account",
        json={"email": "kiet_view@openpact.app", "password": "KietView#2026"},
    )

    # 1. Phụ huynh giao nhiệm vụ -> 201 + hiện trên /parent/overview + ghi audit
    created = parent_client.post(
        f"/tasks/children/{child['id']}",
        json={"title": "Hoàn thành 2 bài Toán OLM", "reward_minutes": 20},
    )
    assert created.status_code == 201, created.text
    task = created.json()
    assert task["status"] == "assigned" and task["reward_minutes"] == 20

    ov = parent_client.get(f"/parent/overview?child_id={child['id']}")
    assert ov.status_code == 200 and "Hoàn thành 2 bài Toán OLM" in ov.text

    # 2. Phụ huynh khác không thể đọc/tạo/xóa nhiệm vụ của trẻ này (chống IDOR -> 404)
    with TestClient(app) as other_parent:
        other_parent.post("/auth/register", json={
            "email": "stranger@openpact.app",
            "full_name": "Other Parent",
            "password": "OtherStrong#2026!",
        })
        ol = other_parent.post("/auth/login", json={"email": "stranger@openpact.app", "password": "OtherStrong#2026!"}).json()
        other_parent.headers["X-CSRF-Token"] = ol["csrf_token"]
        assert other_parent.get(f"/tasks/children/{child['id']}").status_code == 404
        assert other_parent.post(f"/tasks/children/{child['id']}", json={"title": "Fake", "reward_minutes": 10}).status_code == 404
        assert other_parent.delete(f"/tasks/{task['id']}").status_code == 404

    # 3. Tài khoản trẻ xem được nhiệm vụ trên /child/requests, bị chặn tạo/duyệt (403), nhưng báo hoàn thành được
    with TestClient(app) as child_tc:
        cl = child_tc.post("/auth/login", json={"email": "kiet_view@openpact.app", "password": "KietView#2026"}).json()
        child_tc.headers["X-CSRF-Token"] = cl["csrf_token"]

        req_page = child_tc.get("/child/requests")
        assert req_page.status_code == 200
        assert "Hoàn thành 2 bài Toán OLM" in req_page.text
        assert "Hộp thư hai chiều" in req_page.text
        assert "1 thông báo mới" in req_page.text

        focus_page = child_tc.get("/child/focus")
        assert focus_page.status_code == 200 and "Hộp thư có thông báo mới" in focus_page.text

        assert child_tc.post(f"/tasks/children/{child['id']}", json={"title": "Tự giao", "reward_minutes": 30}).status_code == 403
        assert child_tc.post(f"/tasks/{task['id']}/decide", json={"decision": "approved"}).status_code == 403

        comp = child_tc.post(f"/tasks/{task['id']}/complete", json={"child_note": "Con làm xong rồi ạ!"})
        assert comp.status_code == 200 and comp.json()["status"] == "completed_pending"

        # Hộp thư lưu trữ rõ phản hồi của con sau khi báo hoàn thành
        req_after_comp = child_tc.get("/child/requests")
        assert "Phản hồi của em:" in req_after_comp.text and "Con làm xong rồi ạ!" in req_after_comp.text

        # 4. Phụ huynh yêu cầu làm lại -> trẻ nộp lại -> phụ huynh xác nhận thưởng
        rej = parent_client.post(f"/tasks/{task['id']}/decide", json={"decision": "rejected"})
        assert rej.status_code == 200 and rej.json()["status"] == "rejected"

        comp2 = child_tc.post(f"/tasks/{task['id']}/complete", json={"child_note": "Con đã sửa lại bài 2"})
        assert comp2.status_code == 200 and comp2.json()["status"] == "completed_pending"

    ov_pending = parent_client.get(f"/parent/overview?child_id={child['id']}")
    assert "1 nhiệm vụ chờ xác nhận" in ov_pending.text

    appr = parent_client.post(f"/tasks/{task['id']}/decide", json={"decision": "approved"})
    assert appr.status_code == 200 and appr.json()["status"] == "rewarded"
    assert parent_client.post(f"/tasks/{task['id']}/decide", json={"decision": "approved"}).status_code == 409

    ov_rewarded = parent_client.get(f"/parent/overview?child_id={child['id']}")
    assert "+20 phút thưởng hôm nay" in ov_rewarded.text

    # 5. Xóa một nhiệm vụ khác & kiểm tra đầy đủ nhật ký audit trên cả API lẫn trang báo cáo
    t2 = parent_client.post(f"/tasks/children/{child['id']}", json={"title": "Đọc 10 trang sách", "reward_minutes": 15}).json()
    assert parent_client.delete(f"/tasks/{t2['id']}").status_code == 204

    audit_rows = parent_client.get(f"/audit/children/{child['id']}/rules").json()
    actions = {r["action"] for r in audit_rows}
    assert {"task.create", "task.complete", "task.decided", "task.delete"} <= actions

    rep_page = parent_client.get(f"/parent/reports?child_id={child['id']}")
    assert rep_page.status_code == 200 and "Giao nhiệm vụ" in rep_page.text and "Thưởng nhiệm vụ" in rep_page.text


def test_dashboard_pact_presets_and_overview_dynamic_quota(parent_client):
    """Trang Hiệp ước hiển thị preset web/app 4 nhóm tuổi và Tổng quan hiển thị đúng hạn mức thực tế (kể cả khi sửa còn 3p)."""
    from app.api.web import _fmt_min

    c = parent_client.post("/children", json={"display_name": "Bé Bo", "age_group": "6-8"}).json()
    pact = parent_client.get(f"/parent/pact?child_id={c['id']}")
    assert pact.status_code == 200
    assert "discord.exe, roblox.exe, steam.exe" in pact.text
    assert "steam.exe" in pact.text
    assert "07:00–20:00" in pact.text
    assert "06:30–22:00" in pact.text
    assert "06:00–23:00" in pact.text

    # Đổi quota riêng (ví dụ 3p cho demo F1) -> /parent/overview cập nhật đúng theo policy thực tế
    pol = parent_client.get(f"/policy/children/{c['id']}").json()["data"]
    pol["quota_weekday_min"] = 3
    pol["quota_weekend_min"] = 3
    assert parent_client.put(f"/policy/children/{c['id']}", json=pol).status_code == 200

    ov = parent_client.get("/parent/overview")
    assert ov.status_code == 200
    assert f"/ {_fmt_min(3)}" in ov.text

    # Cộng giờ khẩn (add_time) -> tổng hạn mức hiển thị trên overview cộng cả phút thưởng, khớp Agent
    code = parent_client.post("/enroll/code", json={"child_id": c["id"]}).json()["code"]
    dev = parent_client.post("/enroll/claim", json={"code": code, "fingerprint": "fp-bonus-sync-1", "device_name": "PC-Bo"}).json()
    assert parent_client.post("/commands", json={"device_id": dev["device_id"], "type": "add_time", "minutes": 30}).status_code == 201
    ov_bonus = parent_client.get(f"/parent/overview?child_id={c['id']}")
    assert ov_bonus.status_code == 200
    assert f"/ {_fmt_min(33)}" in ov_bonus.text
    assert "+30 phút thưởng hôm nay" in ov_bonus.text


def test_server_and_agent_share_local_weekend_boundary(parent_client, monkeypatch, tmp_path):
    """02:00 sáng Thứ 7 giờ địa phương (+07:00, UTC vẫn là Thứ 6) -> cả Server lẫn Agent cùng dùng quota cuối tuần."""
    from datetime import datetime, timedelta, timezone
    from ogk_agent.enforcer.policy import PolicyEnforcer, default_policy_data
    from ogk_agent.storage.sqlite_cache import SQLiteCache
    import app.api.web as web_mod

    vn_tz = timezone(timedelta(hours=7))
    sat_early_vn = datetime(2026, 12, 26, 2, 0, tzinfo=vn_tz)  # Thứ 7 02:00 (+07) = Thứ 6 19:00 UTC
    assert sat_early_vn.weekday() == 5 and sat_early_vn.astimezone(timezone.utc).weekday() == 4

    monkeypatch.setattr(web_mod, "_local_now", lambda: sat_early_vn)
    c = parent_client.post("/children", json={"display_name": "Bé Tí", "age_group": "6-8"}).json()
    ov = parent_client.get(f"/parent/overview?child_id={c['id']}")
    assert ov.status_code == 200 and f"/ {web_mod._fmt_min(120)}" in ov.text

    cache = SQLiteCache(tmp_path / "tz_weekend.db")
    try:
        enf = PolicyEnforcer(cache, age_group="6-8")
        enf._data = default_policy_data("6-8")
        assert enf.daily_quota_sec(sat_early_vn) == 120 * 60
    finally:
        cache.close()


def test_parent_pause_api_dashboard_banner_and_strict_tray(parent_client: TestClient, monkeypatch):
    """Nút Tạm nghỉ 2h (F4) hiển thị trên cả Parent & Child UI, và TrayApp(strict_tray=True) dừng khi không hiện được (F5)."""
    import sys
    from ogk_agent.tray_ui.tray import TrayApp

    c = parent_client.post("/children", json={"display_name": "Bé Mai", "age_group": "9-11"}).json()
    p_on = parent_client.post(f"/policy/children/{c['id']}/pause?hours=2")
    assert p_on.status_code == 200 and p_on.json()["paused"] is True

    ov = parent_client.get(f"/parent/overview?child_id={c['id']}")
    assert ov.status_code == 200 and "Tắt tạm nghỉ" in ov.text

    # Child-view cũng thấy banner tạm nghỉ trên /child/focus
    parent_client.post(f"/children/{c['id']}/view-account", json={"email": "mai_view@openpact.app", "password": "MaiViewPass#2026"})
    with TestClient(app) as child_tc:
        assert child_tc.post("/auth/login", json={"email": "mai_view@openpact.app", "password": "MaiViewPass#2026"}).status_code == 200
        focus = child_tc.get("/child/focus")
        assert focus.status_code == 200 and "tạm nghỉ kiểm soát" in focus.text

    p_off = parent_client.post(f"/policy/children/{c['id']}/pause?hours=0")
    assert p_off.status_code == 200 and p_off.json()["paused"] is False

    # F5 chống chạy ẩn: nếu thiếu pystray mà strict_tray=True -> raises SystemExit(1)
    monkeypatch.setitem(sys.modules, "pystray", None)
    with pytest.raises(SystemExit) as exc:
        TrayApp(strict_tray=True).run()
    assert exc.value.code == 1


def test_tray_watchdog_auto_suspends_on_timeout_and_resumes_when_icon_returns(tmp_path):
    """Mất tín hiệu Tray quá ngưỡng hoặc lỗi icon -> tự tạm dừng DNS/HTTP/App/Quota, chỉ chạy lại khi icon hiển thị lại."""
    import time
    from ogk_agent.config import AgentConfig

    cfg = AgentConfig(
        data_dir=tmp_path / "watchdog_agent",
        enable_dns_proxy=False,
        enable_http_proxy=False,
        ipc_port=find_free_port(),
        tray_watchdog_timeout_sec=5.0,
    )
    rt = AgentRuntime(cfg)
    rt.ipc.start()
    try:
        ipc_base = f"http://127.0.0.1:{rt.ipc.port}"
        with httpx.Client(base_url=ipc_base, timeout=3.0) as ipc:
            # 1. Tray gửi nhịp tim sống -> vũ trang watchdog, đang giám sát bình thường
            hb = ipc.post("/tray/heartbeat", json={"visible": True})
            assert hb.status_code == 200 and hb.json()["monitoring_suspended"] is False
            assert rt.app_control._paused is False and rt.dns_proxy._paused is False

            # 2. Quá ngưỡng mất tín hiệu Tray -> watchdog tự tạm dừng toàn bộ bộ lọc & đếm quota
            assert rt.check_tray_watchdog(now_mono=time.monotonic() + 10.0) is True
            st = ipc.get("/status").json()
            assert st["monitoring_suspended"] is True
            assert st["tray_visible"] is False
            assert st["monitoring_paused_reason"] == "tray_signal_timeout"
            assert rt.dns_proxy._paused is True
            assert rt.http_proxy._paused is True
            assert rt.app_control._paused is True
            assert rt.quota.external_pause is True

            # 3. Tray hiển thị trở lại -> tự động khôi phục giám sát
            restored = ipc.post("/tray/heartbeat", json={"visible": True})
            assert restored.status_code == 200 and restored.json()["monitoring_suspended"] is False
            st2 = ipc.get("/status").json()
            assert st2["tray_visible"] is True
            assert st2["monitoring_paused_reason"] is None
            assert rt.dns_proxy._paused is False
            assert rt.http_proxy._paused is False
            assert rt.app_control._paused is False
            assert rt.quota.external_pause is False
    finally:
        rt.stop()


def test_agent_enroll_via_local_ipc_before_cli_enroll(live_server: str, make_agent_config):
    """Khởi chạy Agent trước khi ghép đôi -> nhập mã ghép đôi qua Local IPC POST /enroll -> đồng bộ policy ngay."""
    with httpx.Client(base_url=live_server, timeout=10.0) as parent_http:
        parent_http.post("/auth/register", json={
            "email": "ui_enroll@openpact.app",
            "full_name": "UI Enroll Parent",
            "password": "UiEnrollPass#2026",
        })
        login = parent_http.post("/auth/login", json={"email": "ui_enroll@openpact.app", "password": "UiEnrollPass#2026"}).json()
        parent_http.headers["X-CSRF-Token"] = login["csrf_token"]
        child = parent_http.post("/children", json={"display_name": "Bé Na", "age_group": "6-8"}).json()
        code = parent_http.post("/enroll/code", json={"child_id": child["id"]}).json()["code"]

        ipc_port = find_free_port()
        cfg = make_agent_config(server_url="http://127.0.0.1:9", ipc_port=ipc_port)
        rt = AgentRuntime(cfg)
        rt.start(start_ws=True, start_ipc=True)
        try:
            with httpx.Client(base_url=f"http://127.0.0.1:{ipc_port}", timeout=5.0) as ipc:
                st0 = ipc.get("/status").json()
                assert st0["enrolled"] is False

                bad = ipc.post("/enroll", json={"code": "WRONGCOD", "server_url": live_server})
                assert bad.status_code == 400

                ok = ipc.post("/enroll", json={"code": code, "device_name": "PC-UI-Enroll", "server_url": live_server})
                assert ok.status_code == 200, ok.text
                snap = ok.json()
                assert snap["enrolled"] is True
                assert snap["child_id"] == child["id"]
                assert snap["device_name"] == "PC-UI-Enroll"
                assert snap["age_group"] == "6-8"
                assert snap["policy_version"] >= 1

                # Đã ghép đôi rồi -> từ chối ghép đè từ UI (409)
                dup = ipc.post("/enroll", json={"code": code, "server_url": live_server})
                assert dup.status_code == 409
        finally:
            rt.stop()


def test_today_page_tray_lost_banner_not_green_and_no_2h_pause_overlap(tmp_path):
    """Banner mất tín hiệu icon dùng màu cảnh báo (không xanh lá) và không hiển thị kèm tiêu đề Tạm nghỉ 2h."""
    import os
    import subprocess
    import sys
    from pathlib import Path
    from ogk_agent.config import AgentConfig

    agent_dir = str(Path(__file__).resolve().parents[2] / "agent")
    env = dict(os.environ)
    env["PYTHONPATH"] = agent_dir + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")

    tk_script = """
import tkinter as tk
from ogk_agent.tray_ui.page_today import TodayPage
from ogk_agent.tray_ui.theme import THEMES

root = tk.Tk()
root.withdraw()
try:
    page = TodayPage(root, theme=THEMES[1], on_open_request=lambda *_args: None)
    page.pack()

    # 1. Mất tín hiệu icon (kể cả khi status.paused=True do monitoring_suspended=True)
    page.render(
        {
            "device_name": "LAPTOP-TEST",
            "age_group": "15-17",
            "paused": True,
            "parent_paused": False,
            "monitoring_suspended": True,
            "quota": {"used_today_sec": 420, "limit_sec": 9000, "remaining_sec": 8580, "paused": True, "tray_suspended": True},
        },
        {"age_group": "15-17", "paused": True, "monitoring_suspended": True, "recent_blocks": []},
        [],
    )
    root.update_idletasks()
    assert page.tray_banner.winfo_manager() == "pack"
    assert page.pause_banner.winfo_manager() == ""
    assert page.tray_banner._bg_inner != "#0f766e"
    assert "mất biểu tượng hoặc tín hiệu" in page.lbl_tray_banner.cget("text").lower()

    # 2. Phụ huynh bật Tạm nghỉ 2h (tray vẫn bình thường) -> chỉ hiện pause_banner, ẩn tray_banner
    page.render(
        {
            "device_name": "LAPTOP-TEST",
            "age_group": "15-17",
            "paused": True,
            "parent_paused": True,
            "paused_until": "2026-12-28T11:00:00Z",
            "monitoring_suspended": False,
            "quota": {"used_today_sec": 420, "limit_sec": 9000, "remaining_sec": 8580, "paused": True, "tray_suspended": False},
        },
        {"age_group": "15-17", "paused": True, "monitoring_suspended": False, "recent_blocks": []},
        [],
    )
    root.update_idletasks()
    assert page.pause_banner.winfo_manager() == "pack"
    assert page.tray_banner.winfo_manager() == ""
finally:
    root.destroy()
"""
    res = subprocess.run([sys.executable, "-c", tk_script], capture_output=True, text=True, env=env)
    if res.returncode != 0 and "TclError" in res.stderr:
        pytest.skip(f"Tkinter không khả dụng trong môi trường test: {res.stderr.strip()}")
    assert res.returncode == 0, res.stderr

    # 3. Gửi lặp sự kiện mất tín hiệu icon (tray_closed -> tray_exit_0) không gửi trùng thông báo
    cfg = AgentConfig(
        data_dir=tmp_path / "tray_dedup",
        enable_dns_proxy=False,
        enable_http_proxy=False,
        ipc_port=find_free_port(),
    )
    rt = AgentRuntime(cfg)
    try:
        rt.handle_tray_heartbeat(visible=False, error="tray_closed")
        rt.handle_tray_heartbeat(visible=False, error="tray_exit_0")
        notifs = rt.drain_notifications()
        tray_notifs = [n for n in notifs if n.get("kind") == "tray_suspended"]
        assert len(tray_notifs) == 1
        assert rt.monitoring_paused_reason == "tray_closed"
    finally:
        rt.stop()

