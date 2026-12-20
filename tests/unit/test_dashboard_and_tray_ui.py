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
    for path in (
        "/parent/overview",
        f"/parent/rules?child_id={child['id']}",
        f"/parent/reports?child_id={child['id']}",
        f"/parent/pact?child_id={child['id']}",
    ):
        res = parent_client.get(path)
        assert res.status_code == 200, f"{path} returned {res.status_code}"
        assert "OpenGuard Kids" in res.text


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
    assert format_duration(3720) == "1 giờ 02 phút"
    assert format_duration(300) == "5 phút"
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
            assert st.status_code == 200 and "quota" in st.json()

            pol = hc.get("/policy")
            assert pol.status_code == 200
            pol_json = pol.json()
            assert "data" in pol_json and "recent_blocks" in pol_json
            assert "quota_weekday_min" in pol_json["data"]

            rt.push_notification("Nhắc nghỉ mắt", "Nghỉ 20 giây nhé")
            notifs = hc.get("/notifications")
            assert notifs.status_code == 200
            assert len(notifs.json()["items"]) == 1
    finally:
        ipc.stop()
        rt.stop()
