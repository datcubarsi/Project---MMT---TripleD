"""Unit tests cho lược đồ sự kiện tối thiểu (NT2), báo cáo (F3) và chính sách lưu trữ 90 ngày."""
from __future__ import annotations

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app.db import utcnow
from app.main import app
from app.models.child import Child
from app.models.command import ChildRequest, Command
from app.models.device import Device, DeviceToken, EnrollCode
from app.models.event import Event
from app.models.user import AuthSession, User
from app.security.deps import hash_token
from app.security.passwords import hash_password
from app.services.Retention_job import delete_child_data, run_once
from app.services.report import build_summary, render_csv, render_pdf

pytestmark = pytest.mark.unit


def test_event_batch_enforces_minimal_schema_rejects_urls_and_deduplicates(parent_client: TestClient):
    """Lược đồ sự kiện chỉ nhận 9 loại chuẩn, chặn URL đầy đủ ở subject, chống trùng event_id (NT2, F3)."""
    child = parent_client.post("/children", json={"display_name": "Minh Khôi"}).json()
    code = parent_client.post("/enroll/code", json={"child_id": child["id"]}).json()["code"]

    with TestClient(app) as agent_tc:
        claim = agent_tc.post(
            "/enroll/claim",
            json={"code": code, "fingerprint": "fp-events-schema-test", "device_name": "PC"},
        ).json()
        headers = {"Authorization": f"Bearer {claim['access_token']}"}
        now_iso = utcnow().isoformat() + "Z"

        # Từ chối trường lạ (extra="forbid")
        r_extra = agent_tc.post(
            "/events/batch",
            headers=headers,
            json={"events": [{
                "event_id": "evt-00000001",
                "ts": now_iso,
                "device_id": claim["device_id"],
                "child_id": claim["child_id"],
                "type": "domain_query",
                "subject": "wikipedia.org",
                "duration_sec": 0,
                "policy_id": "v1",
                "window_title": "Should be forbidden",
            }]},
        )
        assert r_extra.status_code == 422

        # Từ chối subject chứa full URL (/, ?, #)
        r_url = agent_tc.post(
            "/events/batch",
            headers=headers,
            json={"events": [{
                "event_id": "evt-00000002",
                "ts": now_iso,
                "device_id": claim["device_id"],
                "child_id": claim["child_id"],
                "type": "domain_query",
                "subject": "https://wikipedia.org/wiki/Secret?q=1",
                "duration_sec": 0,
                "policy_id": "v1",
            }]},
        )
        assert r_url.status_code == 422

        # Gửi hợp lệ + trùng lặp event_id + 1 sự kiện tương lai > 10 phút
        valid_evt = {
            "event_id": "evt-valid-0001",
            "ts": now_iso,
            "device_id": claim["device_id"],
            "child_id": claim["child_id"],
            "type": "app_stop",
            "subject": "code.exe",
            "duration_sec": 120,
            "policy_id": "v1",
        }
        future_evt = {
            **valid_evt,
            "event_id": "evt-future-0002",
            "ts": (utcnow() + timedelta(minutes=30)).isoformat() + "Z",
        }
        r_ok = agent_tc.post("/events/batch", headers=headers, json={"events": [valid_evt, valid_evt, future_evt]})
        assert r_ok.status_code == 200
        assert r_ok.json() == {"accepted": 1, "duplicates": 1, "rejected": 1}


def test_retention_job_90_days_and_delete_child_data(db_session):
    """Tác vụ retention tự xóa dữ liệu > 90 ngày nhưng giữ dữ liệu mới; delete_child_data xóa sạch dữ liệu trẻ (F3)."""
    now = utcnow()
    parent = User(email="ret@openpact.app", full_name="Ret Parent", password_hash=hash_password("StrongPass#2026"))
    db_session.add(parent)
    db_session.flush()

    child = Child(parent_id=parent.id, display_name="Bé An")
    db_session.add(child)
    db_session.flush()

    dev = Device(child_id=child.id, parent_id=parent.id, name="PC", fingerprint_hash="b" * 64, consent_by=parent.id)
    db_session.add(dev)
    db_session.flush()

    # Dữ liệu cũ 95 ngày & dữ liệu mới 2 ngày
    db_session.add_all([
        Event(event_id="old-evt-1", ts=now - timedelta(days=95), device_id=dev.id, child_id=child.id,
              type="domain_query", subject="olm.vn", duration_sec=0, policy_id="v1"),
        Event(event_id="new-evt-1", ts=now - timedelta(days=2), device_id=dev.id, child_id=child.id,
              type="domain_query", subject="wikipedia.org", duration_sec=0, policy_id="v1"),
        ChildRequest(child_id=child.id, device_id=dev.id, type="more_time", minutes=15,
                     created_at=now - timedelta(days=95)),
        Command(device_id=dev.id, type="lock", created_by=parent.id, created_at=now - timedelta(days=95)),
        AuthSession(token_hash=hash_token("expired"), csrf_token="c", user_id=parent.id,
                    expires_at=now - timedelta(minutes=1)),
        DeviceToken(device_id=dev.id, token_hash=hash_token("rev"), kind="access",
                    expires_at=now + timedelta(minutes=10), revoked=True),
        EnrollCode(parent_id=parent.id, child_id=child.id, code_hash=hash_token("EC1"),
                   expires_at=now - timedelta(days=2)),
    ])
    db_session.commit()

    counts = run_once(db_session)
    assert counts["events"] == 1
    assert counts["child_requests"] == 1
    assert counts["commands"] == 1
    assert counts["sessions"] == 1
    assert counts["device_tokens"] == 1
    assert counts["enroll_codes"] == 1
    assert db_session.query(Event).count() == 1  # còn new-evt-1

    wiped = delete_child_data(db_session, child.id)
    db_session.commit()
    assert wiped["events"] == 1
    assert db_session.query(Event).count() == 0


def test_report_csv_injection_guard_and_pdf_render(db_session):
    """Xuất CSV chống công thức độc hại (=, +, -, @) và xuất PDF hợp lệ bằng reportlab (F3)."""
    now = utcnow()
    parent = User(email="rep@openpact.app", full_name="Rep Parent", password_hash=hash_password("StrongPass#2026"))
    db_session.add(parent)
    db_session.flush()
    child = Child(parent_id=parent.id, display_name="Minh Khôi")
    db_session.add(child)
    db_session.flush()
    dev = Device(child_id=child.id, parent_id=parent.id, name="PC", fingerprint_hash="c" * 64, consent_by=parent.id)
    db_session.add(dev)
    db_session.flush()

    db_session.add(Event(
        event_id="rep-evt-1",
        ts=now,
        device_id=dev.id,
        child_id=child.id,
        type="app_stop",
        subject="=CMD_INJECT",
        duration_sec=300,
        policy_id="v1",
    ))
    db_session.commit()

    summary = build_summary(db_session, child, now.date(), now.date())
    csv_text = render_csv(summary)
    assert "'=CMD_INJECT" in csv_text

    pdf_bytes = render_pdf(summary)
    assert pdf_bytes.startswith(b"%PDF-")
    assert len(pdf_bytes) > 500
