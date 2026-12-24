"""Theo dõi thời lượng sử dụng trong ngày và thực thi hạn mức (quota), lịch 7×48 và lệnh khóa/mở khóa.

Tính năng:
- Đếm thời gian hoạt động thực tế (`used_today_sec`) dựa trên tín hiệu tương tác Win32 (`GetLastInputInfo`)
  để không tính oan thời gian máy nghỉ/khóa màn hình.
- Áp dụng hạn mức ngày thường (`quota_weekday_min`) / cuối tuần (`quota_weekend_min`) + thời gian cộng thêm (`add_time`).
- Theo dõi ngân sách theo danh mục (`category_budgets_min`) và tự báo `BlocklistManager` khi danh mục hết giờ.
- Phát sự kiện `quota_warning` ở các mốc còn 15 / 5 / 1 phút và khóa máy (`locked`) khi hết giờ,
  ngoài khung lịch 7×48, quá hạn offline `fail_closed`, hoặc nhận lệnh `lock`.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import logging
import os
import threading
import time
from typing import Any, Callable

from ogk_agent.enforcer.policy import PolicyEnforcer
from ogk_agent.storage.sqlite_cache import QuotaSnapshot, SQLiteCache

log = logging.getLogger("ogk_agent.quota")

WARNING_MINUTES = (10, 5, 1)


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
    """Bộ đếm thời lượng và kiểm soát trạng thái khóa thiết bị."""

    def __init__(
        self,
        cache: SQLiteCache,
        policy: PolicyEnforcer,
        *,
        tick_sec: int = 1,
        idle_threshold_sec: int = 300,
        lock_grace_sec: int = 0,
        enforce_os_lock: bool = False,
        on_event: Callable[[str, str, int], None] | None = None,
        on_notify: Callable[[str, str], None] | None = None,
        on_exhausted_categories: Callable[[set[str]], None] | None = None,
    ) -> None:
        self.cache = cache
        self.policy = policy
        self.tick_sec = max(1, int(tick_sec))
        self.idle_threshold_sec = max(10, int(idle_threshold_sec))
        self.lock_grace_sec = max(0, int(lock_grace_sec))
        self.enforce_os_lock = enforce_os_lock
        self._on_event = on_event
        self._on_notify = on_notify
        self._on_exhausted_categories = on_exhausted_categories

        self._lock = threading.RLock()
        today = self._today_str()
        self._state: QuotaSnapshot = self.cache.load_quota(today)
        # Khi phụ huynh bấm Mở khóa thủ công (unlock) giữa lúc hết giờ/ngoài giờ, tạm bỏ qua tự khóa lại
        self._unlock_override_until: float = 0.0
        self._grace_active: bool = False
        self._grace_elapsed_sec: int = 0
        # Theo dõi danh mục gần nhất được truy cập qua DNS để tính ngân sách category_budgets_min
        self._recent_cat_activity: dict[str, float] = {}
        self._last_exhausted: set[str] = set()
        self._persist_counter: int = 0
        self._last_os_lock_at: float = 0.0

        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def reload_from_cache(self) -> None:
        """Nạp lại trạng thái quota từ SQLite (dùng sau khi phụ huynh xóa dữ liệu trẻ)."""
        with self._lock:
            today = self._today_str()
            self._state = self.cache.load_quota(today)
            self._unlock_override_until = 0.0
            self._grace_active = False
            self._grace_elapsed_sec = 0
            self._recent_cat_activity.clear()
            self._last_exhausted = set()
        if self._on_exhausted_categories:
            self._on_exhausted_categories(set())

    def _today_str(self) -> str:
        return self.policy.adjusted_local_now().date().isoformat()

    def _ensure_today(self) -> None:
        today = self._today_str()
        if self._state.date != today:
            self.cache.save_quota(self._state)
            self._state = self.cache.load_quota(today)
            self._unlock_override_until = 0.0
            self._last_exhausted = set()
            if self._on_exhausted_categories:
                self._on_exhausted_categories(set())

    def record_category_activity(self, category: str) -> None:
        """Được DNS Proxy hoặc App Control gọi khi trẻ đang sử dụng một danh mục có ngân sách."""
        if not category or category in ("education", "uncategorized"):
            return
        with self._lock:
            self._recent_cat_activity[category] = time.monotonic()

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
            self._grace_active = False
            self._grace_elapsed_sec = 0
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

    def get_status(self) -> dict[str, Any]:
        with self._lock:
            self._ensure_today()
            base_limit = self.policy.daily_quota_sec()
            total_limit = base_limit + self._state.extra_time_sec
            remaining = max(0, total_limit - self._state.used_today_sec)
            budgets = self.policy.category_budgets_sec()
            cat_status = {}
            for cat, limit_sec in budgets.items():
                used = self._state.category_used_sec.get(cat, 0)
                cat_status[cat] = {
                    "used_sec": used,
                    "limit_sec": limit_sec,
                    "remaining_sec": max(0, limit_sec - used),
                }
            return {
                "date": self._state.date,
                "used_today_sec": self._state.used_today_sec,
                "base_limit_sec": base_limit,
                "extra_time_sec": self._state.extra_time_sec,
                "limit_sec": total_limit,
                "remaining_sec": remaining,
                "locked": self._state.locked,
                "lock_reason": self._state.lock_reason,
                "manual_lock": self._state.manual_lock,
                "paused": self.policy.is_paused,
                "paused_until": self.policy.paused_until_iso,
                "grace_active": self._grace_active,
                "grace_remaining_sec": max(0, self.lock_grace_sec - self._grace_elapsed_sec) if self._grace_active else 0,
                "within_schedule": self.policy.is_within_schedule(),
                "offline_status": self.policy.evaluate_offline_status(),
                "category_budgets": cat_status,
            }

    # ---------- Vòng lặp đếm & thực thi ----------

    def tick(self, elapsed_sec: int | None = None, *, is_active: bool | None = None) -> None:
        """Tiến hành 1 bước kiểm tra hạn mức, lịch 7×48, ngân sách nhóm và trạng thái khóa."""
        step = self.tick_sec if elapsed_sec is None else max(0, int(elapsed_sec))
        active = (get_windows_idle_seconds() < self.idle_threshold_sec) if is_active is None else is_active
        now_mono = time.monotonic()

        exhausted_changed: set[str] | None = None
        warning_to_send: int | None = None
        grace_started_now = False

        with self._lock:
            self._ensure_today()
            if self.policy.is_paused:
                self._grace_active = False
                self._grace_elapsed_sec = 0
                if self._last_exhausted:
                    self._last_exhausted = set()
                    exhausted_changed = set()
                if not self._state.manual_lock:
                    self._transition_lock(False, "")
            else:
                offline_status = self.policy.evaluate_offline_status()

                # Nếu đang không khóa và người dùng đang hoạt động -> cộng thời gian sử dụng
                if active and not self._state.locked and step > 0:
                    self._state.used_today_sec = min(86400, self._state.used_today_sec + step)

                    # Cộng thời lượng cho các danh mục đang hoạt động trong 60 giây gần nhất
                    budgets = self.policy.category_budgets_sec()
                    for cat, limit_sec in budgets.items():
                        last_seen = self._recent_cat_activity.get(cat, 0.0)
                        if now_mono - last_seen <= 60.0:
                            self._state.category_used_sec[cat] = self._state.category_used_sec.get(cat, 0) + step

                # Kiểm tra danh mục vượt ngân sách
                budgets = self.policy.category_budgets_sec()
                exhausted = {
                    cat for cat, limit_sec in budgets.items()
                    if self._state.category_used_sec.get(cat, 0) >= limit_sec
                }
                if exhausted != self._last_exhausted:
                    self._last_exhausted = exhausted
                    exhausted_changed = set(exhausted)

                # Tính hạn mức tổng hôm nay
                total_limit = self.policy.daily_quota_sec() + self._state.extra_time_sec
                remaining_sec = max(0, total_limit - self._state.used_today_sec)

                # Kiểm tra cảnh báo trước khi hết giờ (10p, 5p, 1p) — chỉ cảnh báo các mốc nhỏ hơn hạn mức tổng
                if not self._state.locked and total_limit > 0:
                    for mins in WARNING_MINUTES:
                        if mins * 60 < total_limit and 0 < remaining_sec <= mins * 60 and mins not in self._state.warned_levels:
                            self._state.warned_levels.append(mins)
                            warning_to_send = mins
                            break

                # Đánh giá điều kiện khóa (kèm ân hạn lock_grace_sec để trẻ lưu bài đang làm)
                override_active = now_mono < self._unlock_override_until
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
                        if self.lock_grace_sec > 0 and not self._state.locked:
                            if not self._grace_active:
                                self._grace_active = True
                                self._grace_elapsed_sec = 0
                                grace_started_now = True
                            else:
                                self._grace_elapsed_sec += step
                            if self._grace_elapsed_sec >= self.lock_grace_sec:
                                should_lock, reason = True, "quota_exceeded"
                                self._grace_active = False
                        else:
                            should_lock, reason = True, "quota_exceeded"
                    else:
                        self._grace_active = False
                        self._grace_elapsed_sec = 0

                self._transition_lock(should_lock, reason)

                # Lưu SQLite định kỳ mỗi 10 giây (hoặc ngay khi đổi trạng thái khóa)
                self._persist_counter += step
                if self._persist_counter >= 10 or warning_to_send is not None:
                    self.cache.save_quota(self._state)
                    self._persist_counter = 0

        if grace_started_now:
            self._emit_event("quota_warning", f"grace_{self.lock_grace_sec}s", 0)
            self._push_notify(
                f"Hết giờ — Còn {self.lock_grace_sec} giây lưu bài",
                f"Thời gian sử dụng đã hết. Em có {self.lock_grace_sec} giây để lưu bài đang làm trước khi máy tạm khóa.",
            )

        if exhausted_changed is not None and self._on_exhausted_categories:
            self._on_exhausted_categories(exhausted_changed)
            if exhausted_changed:
                self._push_notify(
                    "Hết ngân sách nhóm nội dung",
                    f"Nhóm {', '.join(sorted(exhausted_changed))} đã hết thời gian cho phép hôm nay.",
                )

        if warning_to_send is not None:
            self._emit_event("quota_warning", f"remaining_{warning_to_send}m", 0)
            self._push_notify(
                f"Còn {warning_to_send} phút sử dụng",
                f"Thời gian sử dụng hôm nay còn khoảng {warning_to_send} phút. Con nhớ lưu bài nhé!",
            )

    def _transition_lock(self, should_lock: bool, reason: str) -> None:
        was_locked = self._state.locked
        self._state.locked = should_lock
        self._state.lock_reason = reason if should_lock else ""

        if should_lock and not was_locked:
            self.cache.save_quota(self._state)
            self._emit_event("locked", reason or "locked", 0)
            log.info("Kích hoạt khóa thiết bị (lý do: %s)", reason)
            if self.enforce_os_lock:
                self._last_os_lock_at = time.monotonic()
                lock_windows_workstation()
        elif should_lock and self.enforce_os_lock:
            # Nếu trẻ mở lại phiên trong khi vẫn đang bị khóa -> nhắc khóa lại sau mỗi 30 giây
            now_m = time.monotonic()
            if now_m - self._last_os_lock_at >= 30.0:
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
        while not self._stop.is_set():
            self.tick()
            self._stop.wait(timeout=self.tick_sec)
