"""Unit tests cho hạn mức thời gian, lịch 7x48, ngoại tuyến, bù lệch giờ và hàng đợi sự kiện (F1, F3, 4.3)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from ogk_agent.enforcer.policy import PolicyEnforcer
from ogk_agent.enforcer.quota import QuotaEnforcer, WARNING_MINUTES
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


def test_quota_enforcer_counting_idle_warnings_lock_and_add_time(tmp_path):
    """Đếm giờ khi hoạt động, không tính khi idle, cảnh báo, khóa khi hết giờ và mở lại khi cộng giờ (F1)."""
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

        # Chạm mốc cảnh báo đầu tiên trong WARNING_MINUTES
        first_warn_min = max(WARNING_MINUTES)
        need_sec = (20 - first_warn_min) * 60 - 60 + 1
        qe.tick(elapsed_sec=need_sec, is_active=True)
        assert any(e[0] == "quota_warning" for e in events)

        # Hết 20 phút -> tự khóa
        qe.tick(elapsed_sec=first_warn_min * 60, is_active=True)
        st = qe.get_status()
        assert st["locked"] is True
        assert st["lock_reason"] == "quota_exceeded"
        assert any(e[0] == "locked" for e in events)

        # Phụ huynh cộng thêm 15 phút -> mở khóa ngay
        qe.apply_add_time(15)
        st2 = qe.get_status()
        assert st2["locked"] is False
        assert st2["extra_time_sec"] == 15 * 60
        assert any(e[0] == "override_granted" for e in events)
    finally:
        cache.close()


def test_quota_short_3min_limit_only_warns_at_1min_and_locks_at_3min(tmp_path):
    """Nghiệm thu F1: đặt quota 3 phút không cảnh báo giả mốc 15p/5p, chỉ cảnh báo mốc 1p và khóa đúng 3 phút."""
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
            enforce_os_lock=False,
            on_event=lambda t, s, _d: warnings.append(s) if t == "quota_warning" else None,
        )

        # Sau 60s (còn 2p): không phát cảnh báo 15p/5p
        qe.tick(elapsed_sec=60, is_active=True)
        assert warnings == []
        assert qe.get_status()["locked"] is False

        # Sau thêm 60s (còn 1p): phát đúng cảnh báo remaining_1m
        qe.tick(elapsed_sec=60, is_active=True)
        assert warnings == ["remaining_1m"]
        assert qe.get_status()["locked"] is False

        # Hết 180s (3 phút): tự khóa đúng hạn mức
        qe.tick(elapsed_sec=60, is_active=True)
        st = qe.get_status()
        assert st["locked"] is True and st["lock_reason"] == "quota_exceeded"
    finally:
        cache.close()


def test_policy_clock_skew_adjustment_neutralizes_clock_rollback(tmp_path):
    """Bù sai lệch clock_skew_sec giúp lùi đồng hồ 3 giờ vẫn giữ đúng thời gian thực đã đối chiếu server (F1, M6)."""
    cache = SQLiteCache(tmp_path / "skew.db")
    try:
        pe = PolicyEnforcer(cache)
        real_now = datetime.now(timezone.utc)
        cache.set_clock_skew_sec(-10800)  # đồng hồ máy bị lùi 3 giờ (-10800s) so với server
        adjusted = pe.adjusted_utc_now()
        assert abs((adjusted - real_now).total_seconds() - 10800) < 5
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
