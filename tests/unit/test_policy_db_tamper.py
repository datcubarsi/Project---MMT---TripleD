"""Tests cho phát hiện giả mạo policy trực tiếp trong DB, cảnh báo Dashboard/Agent và lưu Audit."""
from __future__ import annotations

import copy
import json
import logging

import pytest
from fastapi.testclient import TestClient

from app.db import SessionLocal
from app.main import app
from app.models.audit import AuditLog
from app.models.policy import Policy
from ogk_agent.enforcer.policy import PolicyEnforcer
from ogk_agent.service import AgentRuntime
from ogk_agent.storage.sqlite_cache import SQLiteCache
from sqlalchemy import select

pytestmark = pytest.mark.unit


def _tamper_db_policy(child_id: str, mutator) -> None:
    """Mô phỏng kẻ tấn công mở SQLite và sửa trực tiếp bảng policies."""
    with SessionLocal() as db:
        pol = db.get(Policy, child_id)
        assert pol is not None
        data = copy.deepcopy(pol.data)
        mutator(pol, data)
        pol.data = data
        db.commit()


def test_db_tamper_schedule_blocks_user_view_alerts_parent_and_audits_all_edits(parent_client: TestClient):
    """Sửa trực tiếp schedule/quota/NT6/signature trong DB:
    - Dashboard trẻ KHÔNG hiện thay đổi bị sửa và hiện popup cảnh báo
    - Dashboard phụ huynh hiện popup + banner cảnh báo và ghi MỌI lần sửa vào AuditLog
    - API /policy/device không ký lại dữ liệu bị sửa và trả tampered=True
    """
    child = parent_client.post("/children", json={"display_name": "Bảo Nam", "age_group": "9-11"}).json()
    cid = child["id"]
    parent_client.post(
        f"/children/{cid}/view-account",
        json={"email": "nam_view@openpact.app", "password": "NamViewPass#2026"},
    )
    code = parent_client.post("/enroll/code", json={"child_id": cid}).json()["code"]
    dev = parent_client.post("/enroll/claim", json={"code": code, "fingerprint": "fp-tamper-01", "device_name": "PC-Nam"}).json()
    dev_hdr = {"Authorization": f"Bearer {dev['access_token']}"}

    # 1. Phụ huynh ký chính sách hợp lệ (khung giờ 07:00-21:00)
    pol_v1 = parent_client.get(f"/policy/children/{cid}").json()["data"]
    orig_sched = ["".join("1" if 14 <= i < 42 else "0" for i in range(48))] * 7
    pol_v1["schedule"] = orig_sched
    pol_v1["quota_weekday_min"] = 90
    pol_v1["blocked_domains"] = ["tiktok.com"]
    upd = parent_client.put(f"/policy/children/{cid}", json=pol_v1)
    assert upd.status_code == 200 and upd.json()["version"] == 2

    # Pause/unpause phải giữ chữ ký hợp lệ (không báo giả)
    assert parent_client.post(f"/policy/children/{cid}/pause?hours=1").status_code == 200
    assert parent_client.post(f"/policy/children/{cid}/pause?hours=0").status_code == 200
    ok_read = parent_client.get(f"/policy/children/{cid}").json()
    assert ok_read["tampered"] is False
    ok_ver = ok_read["version"]

    # 2. Kẻ tấn công mở DB sửa trực tiếp schedule (khung thời gian học) -> mở 00:00-24:00 cả tuần, KHÔNG tăng version
    def _edit_schedule(_pol, data):
        data["schedule"] = ["1" * 48] * 7

    _tamper_db_policy(cid, _edit_schedule)

    # API device không được trả up_to_date=True dù version trùng nhau, và không được ký lại dữ liệu bị sửa
    dev_pol = parent_client.get(f"/policy/device?version={ok_ver}", headers=dev_hdr).json()
    assert dev_pol["up_to_date"] is False
    assert dev_pol["tampered"] is True
    assert dev_pol["signature"] == ""
    assert dev_pol["data"]["schedule"] == orig_sched  # giữ bản hợp lệ

    # Heartbeat phải phát hiện tampering ngay cả khi version không đổi
    hb = parent_client.post(
        "/heartbeat",
        headers=dev_hdr,
        json={
            "policy_version": ok_ver,
            "used_today_sec": 0,
            "locked": False,
            "agent_version": "0.1.0",
        },
    ).json()
    assert hb["policy_tampered"] is True
    assert "schedule" in hb["policy_tamper_alert"]["changed_fields"]

    # Dashboard trẻ KHÔNG hiện 00:00–24:00, vẫn hiện 07:00–21:00 và có popup cảnh báo
    with TestClient(app) as child_tc:
        assert child_tc.post("/auth/login", json={"email": "nam_view@openpact.app", "password": "NamViewPass#2026"}).status_code == 200
        trans = child_tc.get("/child/transparency")
        assert trans.status_code == 200
        assert "07:00–21:00" in trans.text
        assert "00:00–24:00" not in trans.text
        assert "modal-policy-tamper" in trans.text
        assert "Có người đã chỉnh policy không hợp lệ" in trans.text

    # Reload thêm lần nữa khi chưa sửa tiếp -> không spam audit trùng
    parent_client.get(f"/parent/overview?child_id={cid}")
    with SessionLocal() as db:
        rows = db.scalars(
            select(AuditLog).where(AuditLog.target == f"child:{cid}", AuditLog.action == "policy.tamper_detected")
        ).all()
        assert len(rows) == 1
        assert "schedule" in rows[0].new_value["changed_fields"]

    # 3. Kẻ tấn công tiếp tục sửa quota_weekday_min -> phải ghi thêm bản audit thứ 2
    def _edit_quota(_pol, data):
        data["quota_weekday_min"] = 999

    _tamper_db_policy(cid, _edit_quota)
    p_rules = parent_client.get(f"/parent/rules?child_id={cid}")
    assert p_rules.status_code == 200
    assert "modal-policy-tamper" in p_rules.text
    assert "999" not in p_rules.text  # editor vẫn nạp giá trị hợp lệ 90p

    # 4. Kẻ tấn công chèn domain NT6 vào blocked_domains trong DB -> phải ghi thêm bản audit thứ 3
    def _edit_nt6(_pol, data):
        data["blocked_domains"] = ["tiktok.com", "tongdai111.vn"]

    _tamper_db_policy(cid, _edit_nt6)
    parent_client.get(f"/parent/overview?child_id={cid}")

    # 5. Kẻ tấn công xóa signature trong DB -> phải ghi thêm bản audit thứ 4
    def _clear_sig(pol, _data):
        pol.signature = None

    _tamper_db_policy(cid, _clear_sig)
    p_rep = parent_client.get(f"/parent/reports?child_id={cid}")
    assert p_rep.status_code == 200
    assert "Cảnh báo sửa policy trái phép" in p_rep.text
    assert "modal-policy-tamper" in p_rep.text

    with SessionLocal() as db:
        tamper_rows = db.scalars(
            select(AuditLog)
            .where(AuditLog.target == f"child:{cid}", AuditLog.action == "policy.tamper_detected")
            .order_by(AuditLog.id)
        ).all()
        assert len(tamper_rows) == 4
        assert "schedule" in tamper_rows[0].new_value["changed_fields"]
        assert "quota_weekday_min" in tamper_rows[1].new_value["changed_fields"]
        assert "blocked_domains" in tamper_rows[2].new_value["changed_fields"]
        assert tamper_rows[3].new_value["reason"] == "missing_signature"

    # 6. Phụ huynh duyệt báo chặn nhầm trong lúc DB đang bị sửa -> KHÔNG được ký lại schedule giả mạo!
    req_res = parent_client.post(
        "/requests",
        headers=dev_hdr,
        json={"type": "false_block", "subject": "scratch.mit.edu", "message": "Trang học"},
    )
    assert req_res.status_code == 201
    req_id = req_res.json()["id"]
    dec = parent_client.post(f"/requests/{req_id}/decide", json={"decision": "approve", "note": "OK"})
    assert dec.status_code == 200

    re_read = parent_client.get(f"/policy/children/{cid}").json()
    assert re_read["tampered"] is False
    assert re_read["data"]["schedule"] == orig_sched
    assert re_read["data"]["quota_weekday_min"] == 90
    assert "scratch.mit.edu" in re_read["data"]["allowed_domains"]
    assert "tongdai111.vn" not in re_read["data"]["blocked_domains"]

    # Lịch sử tamper vẫn còn nguyên trong AuditLog sau khi ký lại
    with SessionLocal() as db:
        kept = db.scalars(
            select(AuditLog).where(AuditLog.target == f"child:{cid}", AuditLog.action == "policy.tamper_detected")
        ).all()
        assert len(kept) == 4


def test_agent_logs_error_and_sets_tamper_alert_on_db_tamper(
    live_server: str, make_agent_config, caplog: pytest.LogCaptureFixture
):
    """Agent console log phải xuất ERROR cảnh báo chữ ký không hợp lệ và giữ nguyên bản hợp lệ + popup alert."""
    import httpx

    caplog.set_level(logging.ERROR)
    hc = httpx.Client(base_url=live_server, timeout=10.0)
    try:
        hc.post("/auth/register", json={"email": "agt_tamp@openpact.app", "full_name": "PH", "password": "StrongPass#2026!"})
        login = hc.post("/auth/login", json={"email": "agt_tamp@openpact.app", "password": "StrongPass#2026!"}).json()
        hc.headers["X-CSRF-Token"] = login["csrf_token"]
        child = hc.post("/children", json={"display_name": "An"}).json()
        orig_sched = ["".join("1" if 14 <= i < 42 else "0" for i in range(48))] * 7
        pol = hc.get(f"/policy/children/{child['id']}").json()["data"]
        pol["schedule"] = orig_sched
        assert hc.put(f"/policy/children/{child['id']}", json=pol).status_code == 200

        code = hc.post("/enroll/code", json={"child_id": child["id"]}).json()["code"]
        rt = AgentRuntime(make_agent_config(server_url=live_server))
        try:
            rt.client.enroll_claim(code, device_name="PC-Tamper")
            rt.heartbeat.beat_once()
            assert rt.policy.data["schedule"] == orig_sched
            assert rt.get_status_snapshot()["policy_tampered"] is False

            # Sửa trực tiếp DB trên live_server SQLite
            _tamper_db_policy(child["id"], lambda _p, d: d.__setitem__("schedule", ["1" * 48] * 7))

            caplog.clear()
            rt.heartbeat.beat_once()

            error_logs = [r.getMessage() for r in caplog.records if r.levelno >= logging.ERROR]
            assert any("KHÔNG HỢP LỆ" in m or "không hợp lệ" in m for m in error_logs), error_logs
            assert rt.policy.data["schedule"] == orig_sched  # KHÔNG áp dụng schedule giả
            st = rt.get_status_snapshot()
            tp = rt.get_transparency_snapshot()
            assert st["policy_tampered"] is True
            assert tp["policy_tampered"] is True
            assert "schedule" in tp["tamper_alert"]["changed_fields"]

            notifs = rt.drain_notifications()
            assert any(n.get("kind") == "policy_tamper" for n in notifs)
        finally:
            rt.stop()
    finally:
        hc.close()


def test_malformed_schedule_fails_closed_on_agent(tmp_path):
    """Nếu schedule bị sai cấu trúc (thiếu ngày/sai độ dài ô), Agent phải fail-closed thay vì fail-open."""
    cache = SQLiteCache(tmp_path / "sched.db")
    try:
        enf = PolicyEnforcer(cache)
        enf._data = {**enf.data, "schedule": ["111"]}  # sai định dạng
        assert enf.is_within_schedule() is False
    finally:
        cache.close()
