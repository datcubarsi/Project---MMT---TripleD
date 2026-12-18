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
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from ogk_agent.security.hmac_verify import verify_policy_signature
from ogk_agent.storage.sqlite_cache import CachedPolicy, SQLiteCache

log = logging.getLogger("ogk_agent.policy")


def default_policy_data() -> dict[str, Any]:
    """Chính sách mặc định an toàn (khớp mặc định 6–11 tuổi bên server) khi chưa tải được bản đầu tiên."""
    weekday = "".join("1" if 14 <= i < 42 else "0" for i in range(48))  # 07:00 - 21:00
    weekend = "".join("1" if 14 <= i < 44 else "0" for i in range(48))  # 07:00 - 22:00
    return {
        "quota_weekday_min": 90,
        "quota_weekend_min": 180,
        "schedule": [weekday] * 5 + [weekend] * 2,
        "app_mode": "blocklist",
        "apps": [],
        "blocked_domains": [],
        "allowed_domains": [],
        "blocked_categories": ["social_media", "inappropriate"],
        "category_budgets_min": {},
        "offline": {"mode": "fail_closed", "max_days": 3},
    }


class PolicyEnforcer:
    """Quản lý vòng đời policy, xác thực chữ ký và phân phối xuống DNS Proxy, Quota, App Control."""

    def __init__(self, cache: SQLiteCache) -> None:
        self.cache = cache
        self._lock = threading.RLock()
        self._version: int = 0
        self._child_id: str = ""
        self._data: dict[str, Any] = default_policy_data()
        self._updated_at: str = ""
        self._subscribers: list[Callable[[dict[str, Any], int], None]] = []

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

    def load_cached(self, device_key: str | bytes | None) -> bool:
        """Nạp policy đã cache từ SQLite khi khởi động; chỉ chấp nhận nếu chữ ký HMAC hợp lệ."""
        cached: CachedPolicy | None = self.cache.load_policy()
        if cached is None:
            self._notify_subscribers()
            return False

        if not device_key:
            log.warning("Không có device_key để xác thực policy trong cache; dùng mặc định an toàn.")
            self._notify_subscribers()
            return False

        if not verify_policy_signature(device_key, cached.child_id, cached.version, cached.data, cached.signature):
            log.error("Chữ ký HMAC của policy trong SQLite cache KHÔNG HỢP LỆ (nghi ngờ bị chỉnh sửa)! Bỏ qua.")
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
            log.error("Xác thực HMAC thất bại cho policy version=%d! Từ chối áp dụng.", version)
            return False

        saved = self.cache.save_policy(child_id, version, data, signature)
        with self._lock:
            self._child_id = saved.child_id
            self._version = saved.version
            self._data = saved.data
            self._updated_at = saved.updated_at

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

    def adjusted_utc_now(self) -> datetime:
        """Thời điểm UTC đã bù sai lệch đồng hồ (chống trẻ chỉnh giờ máy)."""
        skew = self.cache.get_clock_skew_sec()
        return datetime.now(timezone.utc) - timedelta(seconds=skew)

    def adjusted_local_now(self) -> datetime:
        return self.adjusted_utc_now().astimezone()

    def is_within_schedule(self, local_dt: datetime | None = None) -> bool:
        """Kiểm tra thời điểm hiện tại có thuộc khe `'1'` trong ma trận 7×48 hay không."""
        dt = local_dt or self.adjusted_local_now()
        with self._lock:
            schedule = self._data.get("schedule") or []
        if len(schedule) != 7:
            return True
        row = schedule[dt.weekday()]  # 0 = Thứ Hai ... 6 = Chủ Nhật
        if len(row) != 48:
            return True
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
