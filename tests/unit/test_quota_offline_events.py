"""Unit tests cho hạn mức thời gian, lịch 7x48, ân hạn 60s, chống chỉnh đồng hồ, ngân sách nhóm ứng dụng, ngoại tuyến và hàng đợi sự kiện (F1, F3, 4.3)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from ogk_agent.config import AgentConfig
from ogk_agent.enforcer import quota as quota_mod
from ogk_agent.enforcer.app_control import AppController
from ogk_agent.enforcer.policy import PolicyEnforcer
from ogk_agent.enforcer.quota import (
    DEFAULT_GRACE_PERIOD_SEC,
    DEFAULT_IDLE_THRESHOLD_SEC,
    QuotaEnforcer,
    WARNING_MINUTES,
)
from ogk_agent.security.dpapi import DeviceCredentials
from ogk_agent.storage.sqlite_cache import SQLiteCache
from ogk_agent.sync.offline_queue import EventQueue, sanitize_subject

pytestmark = pytest.mark.unit


def test_policy_7x48_schedule_weekday_weekend_and_offline_mode(tmp_path):
    """Kiểm tra ma trận 7x48, hạn mức ngày thường/cuối tuần và fail_closed vs fail_open (F1, 4.3)."""
    cache = SQLiteCache(tmp_path / "pol.db")
    try:
        pe = PolicyEnforcer(cache)
        # Thứ Hai (weekday=0): chỉ mở slot 16..17 (08:00-09:00)
        mon_row = "".join("1" if 16 <= i < 18 else "0" for i in range(48))
        pe._data["schedule"] = [mon_row] + ["1" * 48] * 6
        pe._data["quota_weekday_min"] = 90
        pe._data["quota_weekend_min"] = 180

        mon_open = datetime(2026, 12, 14, 8, 30)   # Thứ Hai 08:30 -> slot 17 ('1')
        mon_closed = datetime(2026, 12, 14, 9, 5)  # Thứ Hai 09:05 -> slot 18 ('0')
        sat_dt = datetime(2026, 12, 19, 10, 0)     # Thứ Bảy
        assert pe.is_within_schedule(mon_open) is True
        assert pe.is_within_schedule(mon_closed) is False
        assert pe.daily_quota_sec(mon_open) == 90 * 60
        assert pe.daily_quota_sec(sat_dt) == 180 * 60

        # Kiểm tra chính sách offline sau max_days=3
        now = datetime.now(timezone.utc)
        cache.touch_online((now - timedelta(days=4)).isoformat())
        pe._data["offline"] = {"mode": "fail_closed", "max_days": 3}
        assert pe.evaluate_offline_status(now) == "fail_closed"

        pe._data["offline"] = {"mode": "fail_open", "max_days": 3}
        assert pe.evaluate_offline_status(now) == "fail_open"
    finally:
        cache.close()


def test_quota_enforcer_counting_idle_warnings_10_5_1_grace_60s_lock_and_add_time(tmp_path):
    """Đếm giờ khi hoạt động, không tính khi idle, cảnh báo 10/5/1p, ân hạn 60s, khóa khi hết giờ và mở lại khi cộng giờ (F1)."""
    assert WARNING_MINUTES == (10, 5, 1)
    assert DEFAULT_IDLE_THRESHOLD_SEC == 300
    assert DEFAULT_GRACE_PERIOD_SEC == 60
    assert AgentConfig().idle_threshold_sec == 300
    assert AgentConfig().grace_period_sec == 60

    cache = SQLiteCache(tmp_path / "quota.db")
    events: list[tuple[str, str, int]] = []
    notifs: list[tuple[str, str]] = []
    exhausted_history: list[set[str]] = []

    try:
        pe = PolicyEnforcer(cache)
        pe.is_within_schedule = lambda _dt=None: True  # cô lập test khỏi giờ hệ thống hiện tại
        pe._data["quota_weekday_min"] = 20
        pe._data["quota_weekend_min"] = 20
        pe._data["category_budgets_min"] = {"games": 1}

        qe = QuotaEnforcer(
            cache,
            pe,
            tick_sec=1,
            grace_period_sec=60,
            enforce_os_lock=False,
            on_event=lambda t, s, d: events.append((t, s, d)),
            on_notify=lambda title, body: notifs.append((title, body)),
            on_exhausted_categories=lambda cats: exhausted_history.append(set(cats)),
        )

        # Idle -> không cộng thời gian sử dụng
        qe.tick(elapsed_sec=300, is_active=False)
        assert qe.get_status()["used_today_sec"] == 0

        # Hoạt động nhóm games 60s -> vượt ngân sách games 1 phút
        qe.record_category_activity("games")
        qe.tick(elapsed_sec=60, is_active=True)
        assert {"games"} in exhausted_history

        # Còn 10 phút -> phát cảnh báo remaining_10m
        qe.tick(elapsed_sec=9 * 60, is_active=True)  # used = 10m, rem = 10m
        assert ("quota_warning", "remaining_10m", 0) in events

        # Còn 5 phút -> phát cảnh báo remaining_5m
        qe.tick(elapsed_sec=5 * 60, is_active=True)  # used = 15m, rem = 5m
        assert ("quota_warning", "remaining_5m", 0) in events

        # Còn 1 phút -> phát cảnh báo remaining_1m
        qe.tick(elapsed_sec=4 * 60, is_active=True)  # used = 19m, rem = 1m
        assert ("quota_warning", "remaining_1m", 0) in events

        # Hết 20 phút -> vào khoảng ân hạn 60 giây để lưu bài (chưa khóa cứng ngay)
        qe.tick(elapsed_sec=60, is_active=True)      # used = 20m, rem = 0
        st_grace = qe.get_status()
        assert st_grace["locked"] is False
        assert st_grace["in_grace_period"] is True
        assert st_grace["grace_remaining_sec"] == 60
        assert ("quota_warning", "grace_60s", 60) in events

        # Sau 30s ân hạn -> vẫn còn 30s để lưu bài
        qe.tick(elapsed_sec=30, is_active=True)
        assert qe.get_status()["locked"] is False
        assert qe.get_status()["grace_remaining_sec"] == 30

        # Hết nốt 30s ân hạn (kể cả trẻ bỏ chuột idle vẫn khóa) -> khóa cứng
        qe.tick(elapsed_sec=30, is_active=False)
        st = qe.get_status()
        assert st["locked"] is True
        assert st["in_grace_period"] is False
        assert st["lock_reason"] == "quota_exceeded"
        assert any(e[0] == "locked" for e in events)

        # Phụ huynh cộng thêm 15 phút -> mở khóa ngay và reset ân hạn
        qe.apply_add_time(15)
        st2 = qe.get_status()
        assert st2["locked"] is False
        assert st2["in_grace_period"] is False
        assert st2["extra_time_sec"] == 15 * 60
        assert any(e[0] == "override_granted" for e in events)
    finally:
        cache.close()


def test_quota_short_3min_limit_warns_at_1min_grace_60s_and_locks(tmp_path):
    """Nghiệm thu F1: đặt quota 3 phút không cảnh báo giả mốc 10p/5p, cảnh báo mốc 1p, ân hạn 60s rồi khóa đúng hạn."""
    cache = SQLiteCache(tmp_path / "short_quota.db")
    warnings: list[str] = []
    try:
        pe = PolicyEnforcer(cache)
        pe.is_within_schedule = lambda _dt=None: True
        pe._data["quota_weekday_min"] = 3
        pe._data["quota_weekend_min"] = 3

        qe = QuotaEnforcer(
            cache,
            pe,
            tick_sec=1,
            grace_period_sec=60,
            enforce_os_lock=False,
            on_event=lambda t, s, _d: warnings.append(s) if t == "quota_warning" else None,
        )

        # Sau 60s (còn 2p): không phát cảnh báo 10p/5p
        qe.tick(elapsed_sec=60, is_active=True)
        assert warnings == []
        assert qe.get_status()["locked"] is False

        # Sau thêm 60s (còn 1p): phát đúng cảnh báo remaining_1m
        qe.tick(elapsed_sec=60, is_active=True)
        assert warnings == ["remaining_1m"]
        assert qe.get_status()["locked"] is False

        # Hết 180s (3 phút): kích hoạt khoảng ân hạn 60 giây lưu bài
        qe.tick(elapsed_sec=60, is_active=True)
        st_g = qe.get_status()
        assert st_g["locked"] is False
        assert st_g["in_grace_period"] is True and st_g["grace_remaining_sec"] == 60
        assert warnings == ["remaining_1m", "grace_60s"]

        # Hết 60s ân hạn: tự khóa cứng đúng hạn
        qe.tick(elapsed_sec=60, is_active=True)
        st = qe.get_status()
        assert st["locked"] is True and st["lock_reason"] == "quota_exceeded"
    finally:
        cache.close()


def test_quota_outside_schedule_locks_immediately_and_workstation_lock_pauses_counting(tmp_path, monkeypatch):
    """Nghiệm thu F1: ngoài khung giờ 7x48 khóa ngay (≤5s, không chờ 60s); khóa màn hình Windows / idle ≥5p không cộng giờ."""
    cache = SQLiteCache(tmp_path / "ws_lock.db")
    try:
        pe = PolicyEnforcer(cache)
        pe.is_within_schedule = lambda _dt=None: True
        pe._data["quota_weekday_min"] = 60
        pe._data["quota_weekend_min"] = 60

        ws_locked = {"val": False}
        idle_sec = {"val": 0.0}
        monkeypatch.setattr(quota_mod, "get_windows_idle_seconds", lambda: idle_sec["val"])

        qe = QuotaEnforcer(
            cache,
            pe,
            tick_sec=1,
            idle_threshold_sec=300,
            grace_period_sec=60,
            enforce_os_lock=False,
            is_workstation_locked=lambda: ws_locked["val"],
        )

        # Đang mở màn hình & không chạm chuột 4 phút (240s < 300s) -> vẫn đếm
        idle_sec["val"] = 240.0
        qe.tick(elapsed_sec=10)
        assert qe.get_status()["used_today_sec"] == 10

        # Không thao tác quá 5 phút (300s) -> dừng đếm
        idle_sec["val"] = 301.0
        qe.tick(elapsed_sec=60)
        assert qe.get_status()["used_today_sec"] == 10

        # Màn hình Windows bị khóa (Win+L) dù idle=0 -> tuyệt đối không đếm
        idle_sec["val"] = 0.0
        ws_locked["val"] = True
        qe.tick(elapsed_sec=120)
        assert qe.get_status()["used_today_sec"] == 10

        # Ngoài khung giờ lịch 7x48 -> khóa ngay trong 1 tick (không chờ ân hạn 60s)
        ws_locked["val"] = False
        pe.is_within_schedule = lambda _dt=None: False
        qe.tick(elapsed_sec=1)
        st = qe.get_status()
        assert st["locked"] is True and st["lock_reason"] == "outside_schedule"
        assert st["in_grace_period"] is False
    finally:
        cache.close()


def test_policy_clock_skew_adjustment_and_3h_rollback_detection(tmp_path):
    """Nghiệm thu F1: lùi đồng hồ 3 giờ -> quota không được tăng/reset và sự kiện clock_tamper bị ghi nhận."""
    cache = SQLiteCache(tmp_path / "skew.db")
    events: list[tuple[str, str, int]] = []
    try:
        pe = PolicyEnforcer(cache)
        pe.is_within_schedule = lambda _dt=None: True
        pe._data["quota_weekday_min"] = 10
        pe._data["quota_weekend_min"] = 10

        # Kiểm tra công thức bù skew cơ bản
        real_now = datetime.now(timezone.utc)
        cache.set_clock_skew_sec(-10800)  # đồng hồ máy bị lùi 3 giờ (-10800s) so với server
        adjusted = pe.adjusted_utc_now()
        assert abs((adjusted - real_now).total_seconds() - 10800) < 5

        # Đặt lại neo chuẩn và dùng hết 120s
        base_wall = datetime(2026, 12, 24, 1, 30, 0, tzinfo=timezone.utc)
        base_mono = 1000.0
        pe.sync_server_time(base_wall, wall_utc=base_wall, now_mono=base_mono)

        qe = QuotaEnforcer(
            cache,
            pe,
            tick_sec=1,
            enforce_os_lock=False,
            on_event=lambda t, s, d: events.append((t, s, d)),
        )
        qe.tick(elapsed_sec=120, is_active=True, now_utc=base_wall + timedelta(seconds=120), now_mono=base_mono + 120.0)
        st_before = qe.get_status(wall_utc=base_wall + timedelta(seconds=120))
        assert st_before["used_today_sec"] == 120
        rem_before = st_before["remaining_sec"]

        # Giả lập trẻ lùi đồng hồ hệ thống 3 giờ (nhảy lùi từ 01:32 về 22:32 ngày hôm trước!)
        rolled_back_wall = base_wall + timedelta(seconds=121) - timedelta(hours=3)
        qe.tick(elapsed_sec=1, is_active=True, now_utc=rolled_back_wall, now_mono=base_mono + 121.0)

        # Quota KHÔNG được tăng hoặc reset sang ngày cũ; sự kiện clock_tamper bị ghi nhận ngay!
        st_after = qe.get_status(wall_utc=rolled_back_wall)
        assert st_after["used_today_sec"] == 121
        assert st_after["remaining_sec"] == rem_before - 1
        assert any(e[0] == "clock_tamper" and "rollback" in e[1] for e in events)
        # Đồng hồ hiệu chỉnh sau khi tự bù skew vẫn đứng đúng ở thời gian thực (không lùi 3 giờ)
        adj_after = pe.adjusted_utc_now(wall_utc=rolled_back_wall)
        assert abs((adj_after - (base_wall + timedelta(seconds=121))).total_seconds()) < 5
    finally:
        cache.close()


def test_server_heartbeat_records_clock_tamper_audit_and_event(parent_client: TestClient):
    """Nghiệm thu F1 phía Server: thiết bị gửi heartbeat bị lùi đồng hồ 3 giờ -> ghi nhận AuditLog & Event."""
    from app.db import SessionLocal
    from app.models.event import Event

    child = parent_client.post("/children", json={"display_name": "Minh Quân"}).json()
    code = parent_client.post("/enroll/code", json={"child_id": child["id"]}).json()["code"]
    dev = parent_client.post(
        "/enroll/claim",
        json={"code": code, "fingerprint": "fp-clock-tamper-1", "device_name": "PC-Quan"},
    ).json()

    tampered_time = (datetime.now(timezone.utc) - timedelta(hours=3)).replace(tzinfo=None).isoformat() + "Z"
    hb = parent_client.post(
        "/heartbeat",
        headers={"Authorization": f"Bearer {dev['access_token']}"},
        json={
            "policy_version": 1,
            "used_today_sec": 120,
            "locked": False,
            "agent_version": "0.1.0",
            "agent_time": tampered_time,
        },
    )
    assert hb.status_code == 200
    assert hb.json()["clock_skew_sec"] <= -10700

    audits = parent_client.get(f"/audit/children/{child['id']}/rules").json()
    assert any(a["action"] == "device.clock_tamper" for a in audits)

    with SessionLocal() as db:
        ev = db.query(Event).filter(Event.child_id == child["id"], Event.type == "clock_tamper").first()
        assert ev is not None and "rollback" in ev.subject


def test_independent_app_group_budgets_education_unlimited_and_games_45m(tmp_path):
    """Nghiệm thu F1 (NÊN CÓ): ngân sách theo nhóm ứng dụng — học tập không giới hạn, trò chơi 45 phút; 2 bộ đếm độc lập."""
    cache = SQLiteCache(tmp_path / "app_budgets.db")
    try:
        pe = PolicyEnforcer(cache)
        pe.is_within_schedule = lambda _dt=None: True
        pe._data["quota_weekday_min"] = 180
        pe._data["quota_weekend_min"] = 180
        pe._data["category_budgets_min"] = {"games": 45}
        pe._data["apps"] = [
            {"name": "olm_app.exe", "sha256": None, "category": "education", "action": "allow"},
            {"name": "roblox.exe", "sha256": None, "category": "games", "action": "limit"},
        ]

        ctrl = AppController(enforce_kill=False)
        ctrl.update_policy(pe.data)

        qe = QuotaEnforcer(
            cache,
            pe,
            tick_sec=1,
            enforce_os_lock=False,
            on_exhausted_categories=ctrl.set_exhausted_categories,
        )

        # 1. Trẻ học tập 60 phút -> chỉ tăng bộ đếm education (không giới hạn), bộ đếm games vẫn = 0
        qe.record_category_activity("education", ttl_sec=5.0)
        qe.tick(elapsed_sec=60 * 60, is_active=True)
        st1 = qe.get_status()
        assert st1["category_budgets"]["education"]["used_sec"] == 3600
        assert st1["category_budgets"]["education"]["unlimited"] is True
        assert st1["category_budgets"]["education"]["limit_sec"] is None
        assert st1["category_budgets"]["games"]["used_sec"] == 0
        assert ctrl.is_blocked("olm_app.exe", None)[0] is False
        assert ctrl.is_blocked("roblox.exe", None)[0] is False

        # 2. Chuyển sang chơi game 45 phút (chỉ record games với mono sau khi TTL education hết hạn)
        now_m = quota_mod.time.monotonic() + 20.0
        with qe._lock:
            qe._recent_cat_activity["games"] = (now_m, 10.0)
        qe.tick(elapsed_sec=45 * 60, is_active=True, now_mono=now_m)

        st2 = qe.get_status()
        # Hai bộ đếm độc lập hoàn toàn: education giữ nguyên 3600s, games đạt đúng 2700s (45 phút)
        assert st2["category_budgets"]["education"]["used_sec"] == 3600
        assert st2["category_budgets"]["games"]["used_sec"] == 45 * 60
        assert st2["category_budgets"]["games"]["remaining_sec"] == 0
        # Chỉ chặn nhóm games, ứng dụng học tập vẫn được phép hoạt động bình thường!
        blocked_game, reason_game = ctrl.is_blocked("roblox.exe", None)
        blocked_edu, _ = ctrl.is_blocked("olm_app.exe", None)
        assert blocked_game is True and reason_game == "budget_exceeded:games"
        assert blocked_edu is False
        assert st2["locked"] is False  # Tổng hạn mức 180p chưa hết -> máy không bị khóa toàn bộ
    finally:
        cache.close()


def test_event_queue_sanitizes_urls_and_stores_offline_batch(tmp_path):
    """EventQueue chỉ lưu siêu dữ liệu tối thiểu, làm sạch URL và giữ nguyên trong SQLite khi offline (NT2, 4.3)."""
    assert sanitize_subject("https://sub.example.com/private/path?token=abc") == "sub.example.com"
    assert sanitize_subject("app:weird/name?") == "app"

    cache = SQLiteCache(tmp_path / "queue.db")

    class StubClient:
        is_enrolled = True
        credentials = DeviceCredentials(
            server_url="http://127.0.0.1:8000",
            device_id="dev1",
            child_id="child1",
            device_name="PC",
            device_key="00" * 32,
            access_token="tok",
            access_expires_at="2099-01-01T00:00:00Z",
            refresh_token="ref",
            refresh_expires_at="2099-01-01T00:00:00Z",
        )

        def send_events_batch(self, _events):
            raise ConnectionError("offline")

    try:
        q = EventQueue(cache, StubClient(), policy_id_provider=lambda: "v2")
        with pytest.raises(ValueError):
            q.enqueue("keylogger_dump", "notepad.exe")

        q.enqueue("domain_query", "https://olm.vn/bai-tap/123?secret=1")
        assert cache.pending_event_count() == 1
        assert q.flush_once() is None  # offline không làm mất hàng đợi
        assert cache.pending_event_count() == 1
        _, payload = cache.peek_events(1)[0]
        assert payload["subject"] == "olm.vn"
        assert payload["policy_id"] == "v2"
        assert set(payload.keys()) == {
            "event_id", "ts", "device_id", "child_id", "type", "subject", "duration_sec", "policy_id"
        }
    finally:
        cache.close()


def test_quota_f1_parameters_grace_period_and_parent_pause(tmp_path):
    """Kiểm tra F1 (cảnh báo 10/5/1p, idle 300s, ân hạn 60s) và F4 (Tạm nghỉ mở khóa & ngừng đếm giờ)."""
    assert WARNING_MINUTES == (10, 5, 1)

    cache = SQLiteCache(tmp_path / "grace_pause.db")
    try:
        pe = PolicyEnforcer(cache)
        pe._data["schedule"] = ["1" * 48] * 7
        pe._data["quota_weekday_min"] = 1
        pe._data["quota_weekend_min"] = 1

        events: list[tuple[str, str, int]] = []
        notifs: list[tuple[str, str]] = []
        qe = QuotaEnforcer(
            cache,
            pe,
            lock_grace_sec=60,
            enforce_os_lock=False,
            on_event=lambda t, s, d: events.append((t, s, d)),
            on_notify=lambda title, body: notifs.append((title, body)),
        )
        assert qe.idle_threshold_sec == 300

        # Dùng hết 60s -> bước vào ân hạn 60s lưu bài, chưa khóa ngay
        qe.tick(elapsed_sec=60, is_active=True)
        st_grace = qe.get_status()
        assert st_grace["locked"] is False
        assert st_grace["grace_active"] is True
        assert st_grace["grace_remaining_sec"] == 60
        assert any("grace_60s" in subj for typ, subj, _ in events if typ == "quota_warning")

        # Hết 60s ân hạn -> khóa với lý do quota_exceeded
        qe.tick(elapsed_sec=60, is_active=True)
        assert qe.get_status()["locked"] is True
        assert qe.get_status()["lock_reason"] == "quota_exceeded"

        # Bật tạm nghỉ 2h -> mở khóa trạng thái quota_exceeded và không cộng used_today_sec
        with pe._lock:
            pe._paused_until = datetime.now(timezone.utc) + timedelta(hours=2)
        used_before = qe.get_status()["used_today_sec"]
        qe.tick(elapsed_sec=30, is_active=True)
        st_paused = qe.get_status()
        assert st_paused["paused"] is True
        assert st_paused["locked"] is False
        assert st_paused["used_today_sec"] == used_before
    finally:
        cache.close()
