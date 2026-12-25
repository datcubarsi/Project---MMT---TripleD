"""Theo dõi thời lượng sử dụng trong ngày và thực thi hạn mức (quota), lịch 7×48 và lệnh khóa/mở khóa.

Tính năng (F1):
- Đếm thời gian hoạt động thực tế (`used_today_sec`) dựa trên trạng thái khóa màn hình Windows
  (`WTSQuerySessionInformationW` / `OpenInputDesktop`) và tín hiệu tương tác Win32 (`GetLastInputInfo`,
  ngưỡng mặc định 5 phút = 300 giây) kết hợp tích lũy `time.monotonic()` để sai số < ±1 giây/giờ.
- Áp dụng hạn mức ngày thường (`quota_weekday_min`) / cuối tuần (`quota_weekend_min`) + thời gian cộng thêm (`add_time`).
- Theo dõi ngân sách độc lập theo nhóm ứng dụng & nội dung (`category_budgets_min`; học tập `education`
  mặc định không giới hạn) và tự báo `BlocklistManager` + `AppController` khi danh mục hết giờ.
- Phát sự kiện `quota_warning` ở các mốc còn 10 / 5 / 1 phút và cấp khoảng ân hạn 60 giây để trẻ lưu bài
  trước khi khóa máy (`locked`) khi hết quota; khóa ngay trong ≤ 5 giây khi ngoài khung lịch 7×48,
  quá hạn offline `fail_closed`, hoặc nhận lệnh `lock`.
- Chống chỉnh đồng hồ hệ thống (cả online & offline): phát hiện nhảy đồng hồ, không cho tăng/reset quota
  và ghi nhận sự kiện `clock_tamper`.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import logging
import os
import threading
import time
from datetime import datetime
from typing import Any, Callable

from ogk_agent.enforcer.policy import PolicyEnforcer
from ogk_agent.storage.sqlite_cache import QuotaSnapshot, SQLiteCache

log = logging.getLogger("ogk_agent.quota")

WARNING_MINUTES = (10, 5, 1)
DEFAULT_IDLE_THRESHOLD_SEC = 300   # 5 phút không thao tác -> dừng đếm (F1)
DEFAULT_GRACE_PERIOD_SEC = 60      # 60 giây ân hạn lưu bài trước khi khóa khi hết quota (F1)


class _LASTINPUTINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT),
        ("dwTime", wintypes.DWORD),
    ]


def get_windows_idle_seconds() -> float:
    """Trả về số giây người dùng không chạm chuột/bàn phím trên Windows (0 nếu không truy vấn được)."""
    if os.name != "nt":
        return 0.0
    try:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        info = _LASTINPUTINFO()
        info.cbSize = ctypes.sizeof(_LASTINPUTINFO)
        if not user32.GetLastInputInfo(ctypes.byref(info)):
            return 0.0
        tick_now = kernel32.GetTickCount() & 0xFFFFFFFF
        elapsed_ms = (tick_now - (info.dwTime & 0xFFFFFFFF)) & 0xFFFFFFFF
        return elapsed_ms / 1000.0
    except Exception:
        return 0.0


def is_windows_workstation_locked() -> bool:
    """Kiểm tra màn hình Windows (Workstation) hiện có đang bị khóa (Win+L / Lock Screen) hay không."""
    if os.name != "nt":
        return False
    try:
        kernel32 = ctypes.windll.kernel32
        wtsapi32 = ctypes.windll.wtsapi32
        # 1. Ưu tiên WTSQuerySessionInformationW (WTSSessionInfoEx = 25): hoạt động trên cả Session 0 & Session 1
        active_sid = kernel32.WTSGetActiveConsoleSessionId()
        if active_sid != 0xFFFFFFFF:
            buf = ctypes.c_void_p()
            nbytes = wintypes.DWORD()
            if wtsapi32.WTSQuerySessionInformationW(0, active_sid, 25, ctypes.byref(buf), ctypes.byref(nbytes)):
                try:
                    if buf.value and nbytes.value >= 16:
                        # WTSINFOEXW: Level (u32), SessionId (u32), SessionState (u32), SessionFlags (u32)
                        vals = (ctypes.c_uint32 * 4).from_address(buf.value)
                        level, flags = int(vals[0]), int(vals[3])
                        if level == 1:
                            if flags == 0:    # WTS_SESSIONSTATE_LOCK
                                return True
                            if flags == 1:    # WTS_SESSIONSTATE_UNLOCK
                                return False
                finally:
                    if buf.value:
                        wtsapi32.WTSFreeMemory(buf)
    except Exception:
        pass

    # 2. Fallback cho interactive session (Session != 0): kiểm tra input desktop qua OpenInputDesktop
    try:
        kernel32 = ctypes.windll.kernel32
        user32 = ctypes.windll.user32
        my_sid = wintypes.DWORD(0)
        if kernel32.ProcessIdToSessionId(os.getpid(), ctypes.byref(my_sid)) and my_sid.value == 0:
            return False  # Windows Service ở Session 0 không có quyền mở desktop người dùng trực tiếp

        hdesk = user32.OpenInputDesktop(0, False, 0x0001)  # DESKTOP_READOBJECTS
        if not hdesk:
            # ERROR_ACCESS_DENIED (5) trên interactive session xảy ra khi đang ở màn hình khóa Winlogon
            return kernel32.GetLastError() == 5
        try:
            name_buf = ctypes.create_unicode_buffer(256)
            needed = wintypes.DWORD()
            if user32.GetUserObjectInformationW(hdesk, 2, name_buf, ctypes.sizeof(name_buf), ctypes.byref(needed)):
                desk_name = (name_buf.value or "").strip().lower()
                return desk_name not in ("", "default")
        finally:
            user32.CloseDesktop(hdesk)
    except Exception:
        return False
    return False


def lock_windows_workstation() -> bool:
    """Khóa màn hình phiên Windows hiện tại bằng `user32.LockWorkStation`."""
    if os.name != "nt":
        return False
    try:
        return bool(ctypes.windll.user32.LockWorkStation())
    except Exception as exc:
        log.warning("Không gọi được LockWorkStation: %s", exc)
        return False


class QuotaEnforcer:
    """Bộ đếm thời lượng thực tế, ân hạn 60 giây, ngân sách nhóm và kiểm soát trạng thái khóa thiết bị."""

    def __init__(
        self,
        cache: SQLiteCache,
        policy: PolicyEnforcer,
        *,
        tick_sec: int = 1,
        idle_threshold_sec: int = DEFAULT_IDLE_THRESHOLD_SEC,
        grace_period_sec: int = DEFAULT_GRACE_PERIOD_SEC,
        lock_grace_sec: int | None = None,
        enforce_os_lock: bool = False,
        on_event: Callable[[str, str, int], None] | None = None,
        on_notify: Callable[[str, str], None] | None = None,
        on_exhausted_categories: Callable[[set[str]], None] | None = None,
        on_clock_tamper: Callable[[int], None] | None = None,
        is_workstation_locked: Callable[[], bool] | None = None,
    ) -> None:
        self.cache = cache
        self.policy = policy
        self.tick_sec = max(1, int(tick_sec))
        self.idle_threshold_sec = max(10, int(idle_threshold_sec))
        effective_grace = grace_period_sec if lock_grace_sec is None else lock_grace_sec
        self.grace_period_sec = max(0, int(effective_grace))
        self.enforce_os_lock = enforce_os_lock
        self._on_event = on_event
        self._on_notify = on_notify
        self._on_exhausted_categories = on_exhausted_categories
        self._on_clock_tamper = on_clock_tamper
        self._is_workstation_locked = is_workstation_locked or is_windows_workstation_locked

        self._lock = threading.RLock()
        today = self._today_str()
        max_seen = self.cache.get_max_seen_date()
        if max_seen and today < max_seen:
            # Không cho phép lùi ngày để reset hạn mức nếu đồng hồ bị sửa trước khi khởi động
            today = max_seen
        self.cache.set_max_seen_date(today)
        self._state: QuotaSnapshot = self.cache.load_quota(today)
        # Khi phụ huynh bấm Mở khóa thủ công (unlock) giữa lúc hết giờ/ngoài giờ, tạm bỏ qua tự khóa lại
        self._unlock_override_until: float = 0.0
        # Theo dõi danh mục đang được sử dụng (qua App Control hoặc DNS Proxy): cat -> (last_seen_mono, ttl_sec)
        self._recent_cat_activity: dict[str, tuple[float, float]] = {}
        self._last_exhausted: set[str] = set()
        self._grace_notified: bool = self._state.grace_used_sec > 0
        self._external_pause: bool = False
        self._persist_counter: int = 0
        self._last_os_lock_at: float = 0.0

        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def set_external_pause(self, paused: bool) -> None:
        """Tạm dừng/chạy lại bộ đếm từ Watchdog bên ngoài (ví dụ mất icon Tray — không chạy ẩn)."""
        with self._lock:
            self._external_pause = bool(paused)
            if self._external_pause:
                self._state.grace_used_sec = 0
                self._grace_notified = False
                if not self._state.manual_lock:
                    self._transition_lock(False, "")

    @property
    def external_pause(self) -> bool:
        with self._lock:
            return self._external_pause

    def reload_from_cache(self) -> None:
        """Nạp lại trạng thái quota từ SQLite (dùng sau khi phụ huynh xóa dữ liệu trẻ)."""
        with self._lock:
            today = self._today_str()
            self._state = self.cache.load_quota(today)
            self._unlock_override_until = 0.0
            self._grace_notified = False
            self._recent_cat_activity.clear()
            self._last_exhausted = set()
        if self._on_exhausted_categories:
            self._on_exhausted_categories(set())

    def _today_str(self, wall_utc: datetime | None = None) -> str:
        return self.policy.adjusted_local_now(wall_utc=wall_utc).date().isoformat()

    def _ensure_today(self, wall_utc: datetime | None = None) -> None:
        today = self._today_str(wall_utc=wall_utc)
        max_seen = self.cache.get_max_seen_date()
        effective_min = max_seen if (max_seen and max_seen > self._state.date) else self._state.date
        if today < effective_min:
            # Chống lùi đồng hồ qua nửa đêm để reset quota về 0
            return
        if today > self._state.date:
            self.cache.save_quota(self._state)
            self.cache.set_max_seen_date(today)
            self._state = self.cache.load_quota(today)
            self._unlock_override_until = 0.0
            self._last_exhausted = set()
            self._grace_notified = self._state.grace_used_sec > 0
            if self._on_exhausted_categories:
                self._on_exhausted_categories(set())

    def record_category_activity(self, category: str, *, ttl_sec: float = 60.0) -> None:
        """Được App Control hoặc DNS Proxy gọi khi trẻ đang sử dụng một nhóm ứng dụng/nội dung.

        Giữ cả `education` (học tập không giới hạn) để ghi nhận bộ đếm độc lập minh bạch.
        """
        cat = (category or "").strip()
        if not cat or cat == "uncategorized":
            return
        now_m = time.monotonic()
        with self._lock:
            self._recent_cat_activity[cat] = (now_m, max(1.0, float(ttl_sec)))

    def _check_clock_tamper(
        self,
        *,
        wall_utc: datetime | None = None,
        now_mono: float | None = None,
    ) -> int | None:
        delta = self.policy.detect_clock_tamper(wall_utc=wall_utc, now_mono=now_mono)
        if delta is None:
            return None
        direction = "rollback" if delta < 0 else "forward"
        abs_sec = abs(delta)
        self._emit_event("clock_tamper", f"clock_{direction}_{abs_sec}s", min(86400, abs_sec))
        self.cache.record_block("system", "system_clock", f"clock_{direction}_{abs_sec}s")
        mins = max(1, round(abs_sec / 60))
        action_txt = "bị lùi" if delta < 0 else "bị chỉnh tăng"
        self._push_notify(
            "Phát hiện chỉnh đồng hồ hệ thống",
            f"Đồng hồ máy tính vừa {action_txt} khoảng {mins} phút. Hạn mức sử dụng không thay đổi và sự kiện đã được ghi nhận.",
        )
        if self._on_clock_tamper:
            try:
                self._on_clock_tamper(delta)
            except Exception as exc:
                log.debug("Lỗi callback on_clock_tamper: %s", exc)
        return delta

    # ---------- Lệnh từ phụ huynh (lock / unlock / add_time) ----------

    def apply_lock(self, reason: str = "parent_lock") -> None:
        with self._lock:
            self._ensure_today()
            self._state.manual_lock = True
            self._unlock_override_until = 0.0
            self._transition_lock(True, reason)
            self.cache.save_quota(self._state)
        self._push_notify("Thiết bị tạm khóa", "Bố/mẹ đã gửi lệnh tạm khóa thiết bị.")

    def apply_unlock(self, grace_minutes: int = 15) -> None:
        with self._lock:
            self._ensure_today()
            prev_reason = self._state.lock_reason
            self._state.manual_lock = False
            # Chỉ cấp thời gian ân hạn nếu máy đang khóa do hết hạn mức/ngoài khung giờ
            if prev_reason in ("quota_exceeded", "outside_schedule"):
                self._unlock_override_until = time.monotonic() + max(1, grace_minutes) * 60
            else:
                self._unlock_override_until = 0.0
            self._transition_lock(False, "")
            self.cache.save_quota(self._state)
        self._push_notify("Thiết bị đã mở khóa", "Bố/mẹ đã mở khóa thiết bị cho con.")

    def apply_add_time(self, minutes: int) -> None:
        added_sec = max(1, int(minutes)) * 60
        with self._lock:
            self._ensure_today()
            self._state.extra_time_sec += added_sec
            self._state.grace_used_sec = 0
            self._grace_notified = False
            # Nếu đang bị khóa do hết hạn mức ngày -> tự mở lại ngay
            if self._state.locked and self._state.lock_reason == "quota_exceeded":
                self._state.locked = False
                self._state.lock_reason = ""
            # Cho phép cảnh báo lại khi gần hết thời gian mới
            self._state.warned_levels = []
            self.cache.save_quota(self._state)

        self._emit_event("override_granted", f"add_time_{minutes}m", added_sec)
        self._push_notify("Đã được cộng thêm giờ", f"Bố/mẹ đã cộng thêm {minutes} phút sử dụng hôm nay.")

    # ---------- Truy vấn trạng thái (cho Heartbeat & Tray UI) ----------

    def _is_in_grace_locked(self, total_limit: int, now_mono: float) -> tuple[bool, int]:
        if self._state.locked or self.grace_period_sec <= 0:
            return False, 0
        if now_mono < self._unlock_override_until:
            return False, 0
        if self._state.used_today_sec >= total_limit and self._state.grace_used_sec < self.grace_period_sec:
            return True, max(0, self.grace_period_sec - self._state.grace_used_sec)
        return False, 0

    def get_status(self, *, wall_utc: datetime | None = None) -> dict[str, Any]:
        with self._lock:
            self._ensure_today(wall_utc=wall_utc)
            base_limit = self.policy.daily_quota_sec(
                self.policy.adjusted_local_now(wall_utc=wall_utc) if wall_utc is not None else None
            )
            total_limit = base_limit + self._state.extra_time_sec
            remaining = max(0, total_limit - self._state.used_today_sec)
            now_m = time.monotonic()
            in_grace, grace_rem = self._is_in_grace_locked(total_limit, now_m)

            budgets = self.policy.category_budgets_sec()
            cat_status: dict[str, dict[str, Any]] = {}
            all_cats = set(budgets.keys()) | set(self._state.category_used_sec.keys())
            for cat in sorted(all_cats):
                used = self._state.category_used_sec.get(cat, 0)
                if cat in budgets and not (cat == "education" and budgets[cat] == 0):
                    limit_sec = budgets[cat]
                    cat_status[cat] = {
                        "used_sec": used,
                        "limit_sec": limit_sec,
                        "remaining_sec": max(0, limit_sec - used),
                        "unlimited": False,
                    }
                else:
                    cat_status[cat] = {
                        "used_sec": used,
                        "limit_sec": None,
                        "remaining_sec": None,
                        "unlimited": True,
                    }
            return {
                "date": self._state.date,
                "used_today_sec": self._state.used_today_sec,
                "base_limit_sec": base_limit,
                "extra_time_sec": self._state.extra_time_sec,
                "limit_sec": total_limit,
                "remaining_sec": remaining,
                "in_grace_period": in_grace,
                "grace_active": in_grace,
                "grace_period_sec": self.grace_period_sec,
                "grace_remaining_sec": grace_rem,
                "locked": self._state.locked,
                "lock_reason": self._state.lock_reason,
                "manual_lock": self._state.manual_lock,
                "paused": self.policy.is_paused or self._external_pause,
                "tray_suspended": self._external_pause,
                "paused_until": self.policy.paused_until_iso,
                "within_schedule": self.policy.is_within_schedule(),
                "offline_status": self.policy.evaluate_offline_status(),
                "category_budgets": cat_status,
            }

    # ---------- Vòng lặp đếm & thực thi ----------

    def tick(
        self,
        elapsed_sec: int | None = None,
        *,
        is_active: bool | None = None,
        now_utc: datetime | None = None,
        now_mono: float | None = None,
    ) -> None:
        """Tiến hành 1 bước kiểm tra chỉnh đồng hồ, hạn mức, ân hạn 60s, lịch 7×48, ngân sách nhóm và khóa máy."""
        step = self.tick_sec if elapsed_sec is None else max(0, int(elapsed_sec))
        mono_now = time.monotonic() if now_mono is None else now_mono

        # Kiểm tra chống chỉnh đồng hồ trước khi đánh giá ngày / lịch / quota
        self._check_clock_tamper(wall_utc=now_utc, now_mono=mono_now)

        if is_active is None:
            ws_locked = self._is_workstation_locked()
            active = (not ws_locked) and (get_windows_idle_seconds() < self.idle_threshold_sec)
        else:
            active = bool(is_active)

        exhausted_changed: set[str] | None = None
        warnings_to_send: list[int] = []
        grace_started_now = False

        with self._lock:
            self._ensure_today(wall_utc=now_utc)
            if self.policy.is_paused or self._external_pause:
                self._state.grace_used_sec = 0
                self._grace_notified = False
                if self._last_exhausted:
                    self._last_exhausted = set()
                    exhausted_changed = set()
                if not self._state.manual_lock:
                    self._transition_lock(False, "")
                self.cache.save_quota(self._state)
                self._persist_counter = 0
            else:
                offline_status = self.policy.evaluate_offline_status(now_utc=now_utc)
                total_limit = self.policy.daily_quota_sec() + self._state.extra_time_sec
                prev_used = self._state.used_today_sec
                was_over_limit = prev_used >= total_limit

                # Nếu đang không khóa và người dùng đang hoạt động -> cộng thời gian sử dụng thực
                if active and not self._state.locked and step > 0:
                    if not was_over_limit:
                        self._state.used_today_sec = min(86400, prev_used + step)
                        if self.grace_period_sec > 0 and self._state.used_today_sec > total_limit:
                            self._state.used_today_sec = total_limit
                    elif self.grace_period_sec == 0:
                        self._state.used_today_sec = min(86400, prev_used + step)

                    for cat, (last_seen, ttl_sec) in list(self._recent_cat_activity.items()):
                        if mono_now - last_seen <= ttl_sec:
                            self._state.category_used_sec[cat] = self._state.category_used_sec.get(cat, 0) + step

                budgets = self.policy.category_budgets_sec()
                exhausted = {
                    cat for cat, limit_sec in budgets.items()
                    if not (cat == "education" and limit_sec == 0)
                    and self._state.category_used_sec.get(cat, 0) >= limit_sec
                }
                if exhausted != self._last_exhausted:
                    self._last_exhausted = exhausted
                    exhausted_changed = set(exhausted)

                remaining_sec = max(0, total_limit - self._state.used_today_sec)

                if not self._state.locked and total_limit > 0 and remaining_sec > 0:
                    for mins in WARNING_MINUTES:
                        if mins * 60 < total_limit and remaining_sec <= mins * 60 and mins not in self._state.warned_levels:
                            self._state.warned_levels.append(mins)
                            warnings_to_send.append(mins)

                override_active = mono_now < self._unlock_override_until
                should_lock = False
                reason = ""

                if self._state.manual_lock:
                    should_lock, reason = True, "parent_lock"
                elif offline_status == "fail_closed":
                    should_lock, reason = True, "offline_fail_closed"
                elif offline_status == "fail_open":
                    should_lock, reason = False, ""
                elif not override_active:
                    if not self.policy.is_within_schedule():
                        should_lock, reason = True, "outside_schedule"
                    elif self._state.used_today_sec >= total_limit:
                        if self.grace_period_sec > 0 and not self._state.locked:
                            if not was_over_limit and self._state.grace_used_sec == 0:
                                overflow = max(0, (prev_used + step) - total_limit) if active else 0
                                self._state.grace_used_sec = min(self.grace_period_sec, overflow)
                                if self._state.grace_used_sec < self.grace_period_sec and not self._grace_notified:
                                    self._grace_notified = True
                                    grace_started_now = True
                            else:
                                if not self._grace_notified:
                                    self._grace_notified = True
                                    grace_started_now = True
                                self._state.grace_used_sec = min(self.grace_period_sec, self._state.grace_used_sec + step)

                            if self._state.grace_used_sec >= self.grace_period_sec:
                                should_lock, reason = True, "quota_exceeded"
                        else:
                            should_lock, reason = True, "quota_exceeded"

                self._transition_lock(should_lock, reason)

                # Lưu SQLite định kỳ mỗi 10 giây (hoặc ngay khi cảnh báo / vào ân hạn)
                self._persist_counter += step
                if self._persist_counter >= 10 or warnings_to_send or grace_started_now:
                    self.cache.save_quota(self._state)
                    self._persist_counter = 0

        if exhausted_changed is not None and self._on_exhausted_categories:
            self._on_exhausted_categories(exhausted_changed)
            if exhausted_changed:
                self._push_notify(
                    "Hết ngân sách nhóm ứng dụng/nội dung",
                    f"Nhóm {', '.join(sorted(exhausted_changed))} đã hết thời gian cho phép hôm nay.",
                )

        # Phát mốc cảnh báo nhỏ nhất gần nhất nếu nhảy qua nhiều mốc, hoặc từng mốc theo thứ tự
        for mins in warnings_to_send:
            self._emit_event("quota_warning", f"remaining_{mins}m", 0)
            self._push_notify(
                f"Còn {mins} phút sử dụng",
                f"Thời gian sử dụng hôm nay còn khoảng {mins} phút. Con nhớ chuẩn bị lưu bài nhé!",
            )

        if grace_started_now:
            self._emit_event("quota_warning", f"grace_{self.grace_period_sec}s", self.grace_period_sec)
            self._push_notify(
                f"Hết giờ — {self.grace_period_sec} giây ân hạn lưu bài!",
                f"Thời gian sử dụng hôm nay đã hết. Con có {self.grace_period_sec} giây để lưu bài đang làm trước khi máy tự khóa.",
            )

    def _transition_lock(self, should_lock: bool, reason: str) -> None:
        was_locked = self._state.locked
        self._state.locked = should_lock
        self._state.lock_reason = reason if should_lock else ""

        if should_lock and not was_locked:
            self.cache.save_quota(self._state)
            self._emit_event("locked", reason or "locked", 0)
            log.info("Kích hoạt khóa thiết bị (lý do: %s)", reason)
            if self.enforce_os_lock and not self._is_workstation_locked():
                self._last_os_lock_at = time.monotonic()
                lock_windows_workstation()
        elif should_lock and self.enforce_os_lock:
            # Nếu trẻ mở lại phiên trong khi vẫn bị khóa (ngoài giờ / hết quota / parent_lock) -> khóa lại trong ≤ 5 giây
            now_m = time.monotonic()
            if now_m - self._last_os_lock_at >= 5.0 and not self._is_workstation_locked():
                self._last_os_lock_at = now_m
                lock_windows_workstation()

    def _emit_event(self, event_type: str, subject: str, duration_sec: int) -> None:
        if self._on_event:
            try:
                self._on_event(event_type, subject, duration_sec)
            except Exception as exc:
                log.debug("Lỗi gửi sự kiện quota %s: %s", event_type, exc)

    def _push_notify(self, title: str, body: str) -> None:
        if self._on_notify:
            try:
                self._on_notify(title, body)
            except Exception as exc:
                log.debug("Lỗi đẩy thông báo quota: %s", exc)

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="ogk-quota", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5.0)
        with self._lock:
            self.cache.save_quota(self._state)

    def _run(self) -> None:
        """Vòng lặp tích lũy `time.monotonic()` chống drift (sai số < ±1s/giờ) và chống tính giờ máy ngủ."""
        last_mono = time.monotonic()
        acc = 0.0
        sleep_jump_cap = max(30.0, float(self.tick_sec) * 10.0)
        while not self._stop.is_set():
            self._stop.wait(timeout=self.tick_sec)
            if self._stop.is_set():
                break
            now_mono = time.monotonic()
            delta = max(0.0, now_mono - last_mono)
            last_mono = now_mono
            if delta > sleep_jump_cap:
                # Máy vừa thức dậy sau Sleep/Hibernate: không cộng thời gian ngủ đông vào thời lượng sử dụng
                acc = 0.0
                self.tick(elapsed_sec=0, now_mono=now_mono)
                continue
            acc += delta
            whole = int(acc)
            acc -= whole
            self.tick(elapsed_sec=whole, now_mono=now_mono)
