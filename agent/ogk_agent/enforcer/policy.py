"""Nạp, xác thực chữ ký HMAC và phân phối bản chính sách (policy) mới nhất.

Khớp hoàn toàn cấu trúc `PolicyData` tại `server/app/services/policy_service.py`:
- Xác thực HMAC bằng `security.hmac_verify` khi nhận từ server và cả khi đọc lại từ SQLite cache.
- Kiểm tra khung giờ 7×48 (`schedule`, hàng 0 = Thứ Hai, 48 ô = mỗi ô 30 phút).
- Đánh giá quy tắc ngoại tuyến `offline` (`fail_closed` / `fail_open` sau `max_days`).
- Hiệu chỉnh đồng hồ dựa trên `clock_skew_sec` để chống trẻ đổi giờ hệ thống vượt giới hạn.
"""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from ogk_agent.security.hmac_verify import verify_policy_signature
from ogk_agent.storage.sqlite_cache import CachedPolicy, SQLiteCache

log = logging.getLogger("ogk_agent.policy")

CLOCK_TAMPER_THRESHOLD_SEC = 120

VALID_AGE_GROUPS: tuple[str, ...] = ("6-8", "9-11", "12-14", "15-17")
DEFAULT_AGE_GROUP = "9-11"

AGE_GROUP_LABELS: dict[str, str] = {
    "6-8": "6 – 8 tuổi",
    "9-11": "9 – 11 tuổi",
    "12-14": "12 – 14 tuổi",
    "15-17": "15 – 17 tuổi",
}

AGE_GROUP_DEFAULTS: dict[str, dict[str, int]] = {
    "6-8": {"daily_limit_min": 60, "quota_weekday_min": 60, "quota_weekend_min": 120},
    "9-11": {"daily_limit_min": 90, "quota_weekday_min": 90, "quota_weekend_min": 180},
    "12-14": {"daily_limit_min": 120, "quota_weekday_min": 120, "quota_weekend_min": 180},
    "15-17": {"daily_limit_min": 150, "quota_weekday_min": 150, "quota_weekend_min": 240},
}


def _schedule_window(wd_start: int, wd_end: int, we_start: int, we_end: int) -> list[str]:
    """Tạo lịch 7 ngày (mỗi ngày 48 ô 30 phút, '1' là được phép dùng máy)."""
    def day(first: int, last: int) -> str:
        return "".join("1" if first <= i < last else "0" for i in range(48))

    return [day(wd_start, wd_end)] * 5 + [day(we_start, we_end)] * 2


AGE_GROUP_POLICY_PRESETS: dict[str, dict[str, Any]] = {
    "6-8": {
        "schedule": _schedule_window(14, 40, 14, 42),  # 07:00-20:00 / 07:00-21:00
        "app_mode": "blocklist",
        "apps": [
            {"name": "discord.exe", "sha256": None, "category": "social_media", "action": "block"},
            {"name": "roblox.exe", "sha256": None, "category": "games", "action": "block"},
            {"name": "steam.exe", "sha256": None, "category": "games", "action": "block"},
        ],
        "blocked_categories": ["social_media", "inappropriate", "games"],
        "category_budgets_min": {"entertainment": 30},
    },
    "9-11": {
        "schedule": _schedule_window(14, 42, 14, 44),  # 07:00-21:00 / 07:00-22:00
        "app_mode": "blocklist",
        "apps": [],
        "blocked_categories": ["social_media", "inappropriate"],
        "category_budgets_min": {},
    },
    "12-14": {
        "schedule": _schedule_window(13, 44, 13, 45),  # 06:30-22:00 / 06:30-22:30
        "app_mode": "blocklist",
        "apps": [{"name": "steam.exe", "sha256": None, "category": "games", "action": "block"}],
        "blocked_categories": ["social_media", "inappropriate"],
        "category_budgets_min": {"games": 45, "entertainment": 60},
    },
    "15-17": {
        "schedule": _schedule_window(12, 46, 12, 47),  # 06:00-23:00 / 06:00-23:30
        "app_mode": "blocklist",
        "apps": [],
        "blocked_categories": ["inappropriate"],
        "category_budgets_min": {"social_media": 45, "games": 60, "entertainment": 90},
    },
}


def normalize_age_group(age_group: str | None) -> str:
    """Chuẩn hóa mã nhóm tuổi; nếu lạ hoặc trống thì dùng mặc định 9-11 tuổi."""
    clean = (age_group or "").strip()
    return clean if clean in AGE_GROUP_DEFAULTS else DEFAULT_AGE_GROUP


def defaults_for_age_group(age_group: str | None) -> dict[str, int]:
    """Lấy hạn mức mặc định theo từng nhóm tuổi (6-8, 9-11, 12-14, 15-17)."""
    return dict(AGE_GROUP_DEFAULTS[normalize_age_group(age_group)])


def age_group_policy_preset(age_group: str | None) -> dict[str, Any]:
    """Lấy bản sao preset web/app/lịch mặc định theo nhóm tuổi."""
    preset = AGE_GROUP_POLICY_PRESETS[normalize_age_group(age_group)]
    return {
        "schedule": list(preset["schedule"]),
        "app_mode": preset["app_mode"],
        "apps": [dict(app) for app in preset["apps"]],
        "blocked_categories": list(preset["blocked_categories"]),
        "category_budgets_min": dict(preset["category_budgets_min"]),
    }


def default_policy_data(age_group: str | None = None) -> dict[str, Any]:
    """Chính sách mặc định an toàn theo nhóm tuổi khi chưa tải được bản đầu tiên."""
    d = defaults_for_age_group(age_group)
    p = age_group_policy_preset(age_group)
    return {
        "quota_weekday_min": d["quota_weekday_min"],
        "quota_weekend_min": d["quota_weekend_min"],
        "schedule": p["schedule"],
        "app_mode": p["app_mode"],
        "apps": p["apps"],
        "blocked_domains": [],
        "allowed_domains": [],
        "blocked_categories": p["blocked_categories"],
        "category_budgets_min": p["category_budgets_min"],
        "offline": {"mode": "fail_closed", "max_days": 3},
    }


class PolicyEnforcer:
    """Quản lý vòng đời policy, xác thực chữ ký và phân phối xuống DNS Proxy, Quota, App Control."""

    def __init__(self, cache: SQLiteCache, *, age_group: str | None = None) -> None:
        self.cache = cache
        self._lock = threading.RLock()
        self._version: int = 0
        self._child_id: str = ""
        saved_age = cache.get_meta("age_group") if age_group is None else age_group
        self._age_group: str = normalize_age_group(saved_age)
        self._paused_until: datetime | None = self._parse_utc_iso(cache.get_meta("paused_until"))
        self._data: dict[str, Any] = default_policy_data(self._age_group)
        self._updated_at: str = ""
        self._tamper_alert: dict[str, Any] | None = None
        self._subscribers: list[Callable[[dict[str, Any], int], None]] = []

        # Neo đồng hồ đơn điệu (monotonic anchor) + high-water mark chống chỉnh đồng hồ hệ thống (F1)
        now_wall = datetime.now(timezone.utc)
        now_mono = time.monotonic()
        stored_skew = self.cache.get_clock_skew_sec()
        candidate_utc = now_wall - timedelta(seconds=stored_skew)
        trusted = self.cache.get_trusted_utc()
        self._startup_tamper_delta_sec: int | None = None
        if trusted is not None and candidate_utc < trusted - timedelta(seconds=CLOCK_TAMPER_THRESHOLD_SEC):
            # Đồng hồ bị lùi trước khi Agent khởi động lại -> khóa chặt ở mốc trusted, bù skew ngay
            self._startup_tamper_delta_sec = int((candidate_utc - trusted).total_seconds())
            new_skew = int((now_wall - trusted).total_seconds())
            self.cache.set_clock_skew_sec(new_skew)
            stored_skew = new_skew
            self._anchor_utc = trusted
        else:
            self._anchor_utc = max(candidate_utc, trusted) if trusted is not None else candidate_utc
            self.cache.set_trusted_utc(self._anchor_utc)
        self._anchor_mono: float = now_mono
        self._last_checked_skew: int = stored_skew
        self._last_trusted_persist_mono: float = now_mono

    @staticmethod
    def _parse_utc_iso(raw: str | None) -> datetime | None:
        if not raw:
            return None
        try:
            dt = datetime.fromisoformat(str(raw).rstrip("Z"))
            return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
        except ValueError:
            return None

    def subscribe(self, callback: Callable[[dict[str, Any], int], None]) -> None:
        """Đăng ký hàm nhận thông báo mỗi khi chính sách thay đổi."""
        with self._lock:
            self._subscribers.append(callback)

    @property
    def version(self) -> int:
        with self._lock:
            return self._version

    @property
    def policy_id(self) -> str:
        with self._lock:
            return f"v{self._version}"

    @property
    def data(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._data)

    @property
    def updated_at(self) -> str:
        with self._lock:
            return self._updated_at

    @property
    def tamper_alert(self) -> dict[str, Any] | None:
        with self._lock:
            return dict(self._tamper_alert) if self._tamper_alert is not None else None

    def record_tamper_alert(self, alert: dict[str, Any]) -> None:
        with self._lock:
            self._tamper_alert = dict(alert)

    def clear_tamper_alert(self) -> None:
        with self._lock:
            self._tamper_alert = None

    @property
    def age_group(self) -> str:
        with self._lock:
            return self._age_group

    @property
    def age_label(self) -> str:
        with self._lock:
            return AGE_GROUP_LABELS.get(self._age_group, AGE_GROUP_LABELS[DEFAULT_AGE_GROUP])

    @property
    def daily_limit_min(self) -> int:
        with self._lock:
            return defaults_for_age_group(self._age_group)["daily_limit_min"]

    @property
    def is_paused(self) -> bool:
        with self._lock:
            until = self._paused_until
        if until is None:
            return False
        return self.adjusted_utc_now() < until

    @property
    def paused_until_iso(self) -> str | None:
        with self._lock:
            until = self._paused_until
        if until is None or self.adjusted_utc_now() >= until:
            return None
        return until.astimezone(timezone.utc).replace(tzinfo=None).isoformat() + "Z"

    def set_age_group(self, age_group: str | None, *, reset_defaults: bool = False) -> str:
        """Cập nhật nhóm tuổi hiện tại của trẻ (và nạp hạn mức mặc định nếu chưa có policy riêng)."""
        norm = normalize_age_group(age_group)
        self.cache.set_meta("age_group", norm)
        if age_group is None and reset_defaults:
            self.cache.set_meta("paused_until", "")
        with self._lock:
            self._age_group = norm
            if age_group is None and reset_defaults:
                self._paused_until = None
            if reset_defaults and self._version == 0:
                self._data = default_policy_data(norm)
        return norm

    def load_cached(self, device_key: str | bytes | None) -> bool:
        """Nạp policy đã cache từ SQLite khi khởi động; chỉ chấp nhận nếu chữ ký HMAC hợp lệ."""
        saved_age = self.cache.get_meta("age_group")
        if saved_age:
            with self._lock:
                self._age_group = normalize_age_group(saved_age)
                if self._version == 0:
                    self._data = default_policy_data(self._age_group)
        saved_pause = self._parse_utc_iso(self.cache.get_meta("paused_until"))
        with self._lock:
            self._paused_until = saved_pause

        cached: CachedPolicy | None = self.cache.load_policy()
        if cached is None:
            self._notify_subscribers()
            return False

        if not device_key:
            log.warning("Không có device_key để xác thực policy trong cache; dùng mặc định an toàn.")
            self._notify_subscribers()
            return False

        if not verify_policy_signature(device_key, cached.child_id, cached.version, cached.data, cached.signature):
            msg = "Chữ ký HMAC của policy trong SQLite cache KHÔNG HỢP LỆ (nghi ngờ có người chỉnh sửa trái phép)! Đã từ chối áp dụng."
            log.error(msg)
            self.record_tamper_alert({
                "tampered": True,
                "reason": "invalid_local_cache_signature",
                "message": msg,
                "changed_fields": ["local_cache"],
                "valid_version": self._version,
                "tampered_version": cached.version,
                "detected_at": datetime.now(timezone.utc).replace(tzinfo=None).isoformat() + "Z",
            })
            self._notify_subscribers()
            return False

        with self._lock:
            self._child_id = cached.child_id
            self._version = cached.version
            self._data = cached.data
            self._updated_at = cached.updated_at

        log.info("Đã nạp policy hợp lệ từ cache: version=%d", cached.version)
        self._notify_subscribers()
        return True

    def apply_remote_policy(self, payload: dict[str, Any], device_key: str | bytes) -> bool:
        """Xác thực chữ ký của phản hồi `GET /policy/device`, lưu cache và áp dụng nóng."""
        if payload.get("tampered"):
            alert = payload.get("tamper_alert") if isinstance(payload.get("tamper_alert"), dict) else {}
            msg = str(
                alert.get("message")
                or "Chữ ký HMAC của policy KHÔNG HỢP LỆ! Có người đã chỉnh sửa policy trái phép trong cơ sở dữ liệu."
            )
            log.error("%s (từ chối áp dụng thay đổi không hợp lệ, giữ nguyên policy v%d)", msg, self.version)
            self.record_tamper_alert({
                "tampered": True,
                "reason": alert.get("reason") or "invalid_db_signature",
                "message": msg,
                "changed_fields": list(alert.get("changed_fields") or []),
                "valid_version": alert.get("valid_version", self.version),
                "tampered_version": alert.get("tampered_version"),
                "detected_at": alert.get("detected_at") or (datetime.now(timezone.utc).replace(tzinfo=None).isoformat() + "Z"),
            })
            return False

        if payload.get("up_to_date"):
            return True

        child_id = str(payload.get("child_id", ""))
        version = int(payload.get("version", 0))
        data = payload.get("data")
        signature = str(payload.get("signature", ""))

        if not child_id or not isinstance(data, dict) or version <= 0:
            log.error("Định dạng phản hồi policy từ server không hợp lệ.")
            return False

        if not verify_policy_signature(device_key, child_id, version, data, signature):
            msg = f"Xác thực HMAC thất bại cho policy version={version}! Chữ ký không hợp lệ, từ chối áp dụng."
            log.error(msg)
            self.record_tamper_alert({
                "tampered": True,
                "reason": "invalid_signature",
                "message": msg,
                "changed_fields": ["signature"],
                "valid_version": self.version,
                "tampered_version": version,
                "detected_at": datetime.now(timezone.utc).replace(tzinfo=None).isoformat() + "Z",
            })
            return False

        saved = self.cache.save_policy(child_id, version, data, signature)
        raw_age = payload.get("age_group")
        norm_age = normalize_age_group(raw_age) if raw_age is not None else None
        if norm_age is not None:
            self.cache.set_meta("age_group", norm_age)
        paused_dt = self._parse_utc_iso(payload.get("paused_until")) if "paused_until" in payload else self._paused_until
        if "paused_until" in payload:
            self.cache.set_meta("paused_until", str(payload.get("paused_until") or ""))
        with self._lock:
            self._child_id = saved.child_id
            self._version = saved.version
            self._data = saved.data
            self._updated_at = saved.updated_at
            self._tamper_alert = None
            if "paused_until" in payload:
                self._paused_until = paused_dt
            if norm_age is not None:
                self._age_group = norm_age

        self._notify_subscribers()
        return True

    def _notify_subscribers(self) -> None:
        with self._lock:
            snap_data = dict(self._data)
            snap_ver = self._version
            subs = list(self._subscribers)
        for cb in subs:
            try:
                cb(snap_data, snap_ver)
            except Exception as exc:
                log.exception("Lỗi khi phân phối policy tới module đăng ký: %s", exc)

    # ---------- Đồng hồ hiệu chỉnh, lịch 7x48 và chính sách ngoại tuyến ----------

    def sync_server_time(
        self,
        server_utc: datetime,
        *,
        wall_utc: datetime | None = None,
        now_mono: float | None = None,
    ) -> int:
        """Neo lại đồng hồ đáng tin cậy theo thời gian chuẩn từ Server và trả về clock_skew_sec mới."""
        srv = server_utc.astimezone(timezone.utc) if server_utc.tzinfo else server_utc.replace(tzinfo=timezone.utc)
        wall = wall_utc or datetime.now(timezone.utc)
        if wall.tzinfo is None:
            wall = wall.replace(tzinfo=timezone.utc)
        mono = time.monotonic() if now_mono is None else now_mono
        skew = int((wall - srv).total_seconds())
        with self._lock:
            self._anchor_utc = srv
            self._anchor_mono = mono
            self._last_checked_skew = skew
            self._last_trusted_persist_mono = mono
            self.cache.set_clock_skew_sec(skew)
            self.cache.set_trusted_utc(srv)
        return skew

    def detect_clock_tamper(
        self,
        *,
        wall_utc: datetime | None = None,
        now_mono: float | None = None,
        threshold_sec: int = CLOCK_TAMPER_THRESHOLD_SEC,
    ) -> int | None:
        """Phát hiện chỉnh đồng hồ hệ thống cục bộ (cả online & offline) bằng đồng hồ đơn điệu.

        Trả về độ lệch nhảy đột ngột (giây, âm = lùi đồng hồ, dương = tua nhanh) nếu vượt ngưỡng;
        đồng thời tự động cập nhật `clock_skew_sec` để trung hòa việc chỉnh đồng hồ ngay lập tức.
        """
        wall = wall_utc or datetime.now(timezone.utc)
        if wall.tzinfo is None:
            wall = wall.replace(tzinfo=timezone.utc)
        mono = time.monotonic() if now_mono is None else now_mono

        with self._lock:
            if self._startup_tamper_delta_sec is not None:
                delta = self._startup_tamper_delta_sec
                self._startup_tamper_delta_sec = None
                return delta

            cur_skew = self.cache.get_clock_skew_sec()
            if cur_skew != self._last_checked_skew:
                # Đồng bộ lại neo nếu skew được cập nhật từ bên ngoài (heartbeat hoặc test)
                self._anchor_utc = wall - timedelta(seconds=cur_skew)
                self._anchor_mono = mono
                self._last_checked_skew = cur_skew
                return None

            elapsed = max(0.0, mono - self._anchor_mono)
            expected_utc = self._anchor_utc + timedelta(seconds=elapsed)
            effective_wall = wall - timedelta(seconds=cur_skew)
            jump_sec = int((effective_wall - expected_utc).total_seconds())

            if abs(jump_sec) >= threshold_sec:
                # Tự động bù skew để adjusted_utc_now() tiếp tục chạy đúng theo expected_utc
                new_skew = int((wall - expected_utc).total_seconds())
                self.cache.set_clock_skew_sec(new_skew)
                self._last_checked_skew = new_skew
                self.cache.set_trusted_utc(expected_utc)
                self._last_trusted_persist_mono = mono
                log.warning(
                    "Phát hiện chỉnh đồng hồ hệ thống (jump=%+ds)! Đã bù clock_skew=%+ds để bảo toàn hạn mức.",
                    jump_sec,
                    new_skew,
                )
                return jump_sec

            if mono - self._last_trusted_persist_mono >= 30.0:
                self.cache.set_trusted_utc(effective_wall)
                self._last_trusted_persist_mono = mono
            return None

    def adjusted_utc_now(self, wall_utc: datetime | None = None) -> datetime:
        """Thời điểm UTC đã bù sai lệch đồng hồ (chống trẻ chỉnh giờ máy)."""
        now_w = wall_utc or datetime.now(timezone.utc)
        if now_w.tzinfo is None:
            now_w = now_w.replace(tzinfo=timezone.utc)
        skew = self.cache.get_clock_skew_sec()
        return now_w - timedelta(seconds=skew)

    def adjusted_local_now(self, wall_utc: datetime | None = None) -> datetime:
        return self.adjusted_utc_now(wall_utc=wall_utc).astimezone()

    def is_within_schedule(self, local_dt: datetime | None = None) -> bool:
        """Kiểm tra thời điểm hiện tại có thuộc khe `'1'` trong ma trận 7×48 hay không."""
        dt = local_dt or self.adjusted_local_now()
        with self._lock:
            schedule = self._data.get("schedule") or []
        if len(schedule) != 7:
            log.error("Cấu trúc schedule không hợp lệ (cần 7 hàng, nhận %d) -> fail-closed.", len(schedule))
            return False
        row = schedule[dt.weekday()]  # 0 = Thứ Hai ... 6 = Chủ Nhật
        if not isinstance(row, str) or len(row) != 48:
            log.error("Cấu trúc hàng schedule không hợp lệ (cần 48 khe 30p) -> fail-closed.")
            return False
        slot = dt.hour * 2 + (dt.minute // 30)
        return row[slot] == "1"

    def evaluate_offline_status(self, now_utc: datetime | None = None) -> str:
        """Trả về `'ok'`, `'fail_closed'` hoặc `'fail_open'` dựa trên thời gian mất kết nối server."""
        last_online = self.cache.get_last_online_at()
        if last_online is None:
            return "ok"

        now = now_utc or self.adjusted_utc_now()
        with self._lock:
            offline_cfg = self._data.get("offline") or {}
        mode = str(offline_cfg.get("mode", "fail_closed"))
        max_days = max(1, int(offline_cfg.get("max_days", 3)))

        if now - last_online > timedelta(days=max_days):
            return "fail_open" if mode == "fail_open" else "fail_closed"
        return "ok"

    def daily_quota_sec(self, local_dt: datetime | None = None) -> int:
        """Hạn mức gốc (giây) cho ngày hiện tại: Thứ 2–6 dùng weekday, Thứ 7–CN dùng weekend."""
        dt = local_dt or self.adjusted_local_now()
        with self._lock:
            if dt.weekday() >= 5:
                minutes = int(self._data.get("quota_weekend_min", 180))
            else:
                minutes = int(self._data.get("quota_weekday_min", 90))
        return max(0, minutes) * 60

    def category_budgets_sec(self) -> dict[str, int]:
        with self._lock:
            raw = self._data.get("category_budgets_min") or {}
        return {str(k): max(0, int(v)) * 60 for k, v in raw.items()}
