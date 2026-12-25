"""Hàng đợi sự kiện ngoại tuyến và đồng bộ theo lô lên `POST /events/batch`.

Tuân thủ nghiêm ngặt lược đồ tối thiểu (NT2) của `server/app/api/events.py`:
- Chỉ cho phép 9 loại sự kiện chuẩn (`app_start`, `app_stop`, `domain_query`, `blocked_app`,
  `blocked_domain`, `quota_warning`, `locked`, `unlock_request`, `override_granted`).
- `subject` được chuẩn hóa theo regex `^[A-Za-z0-9._ -]{1,253}$` (loại bỏ hoàn toàn đường dẫn URL).
- Gắn `event_id` duy nhất (chống trùng phía server) và hiệu chỉnh thời gian theo `clock_skew_sec`.
"""
from __future__ import annotations

import logging
import re
import threading
import uuid
from datetime import datetime, timedelta, timezone
from typing import Callable

import httpx

from ogk_agent.storage.sqlite_cache import SQLiteCache
from ogk_agent.sync.client import DeviceRevokedError, ServerClient

log = logging.getLogger("ogk_agent.offline_queue")

VALID_EVENT_TYPES = frozenset(
    {
        "app_start",
        "app_stop",
        "domain_query",
        "blocked_app",
        "blocked_domain",
        "quota_warning",
        "locked",
        "unlock_request",
        "override_granted",
        "clock_tamper",
    }
)

_CLEAN_SUBJECT_RE = re.compile(r"[^A-Za-z0-9._ \-]")


def sanitize_subject(raw: str) -> str:
    """Chuẩn hóa subject thành tên miền hoặc tên ứng dụng hợp lệ (không chứa URL đầy đủ)."""
    val = (raw or "").strip()
    # Nếu lỡ có scheme hoặc path thì chỉ lấy phần host/tên tệp
    if "://" in val:
        val = val.split("://", 1)[1]
    for sep in ("/", "?", "#", "@", ":"):
        if sep in val:
            val = val.split(sep, 1)[0]
    val = _CLEAN_SUBJECT_RE.sub("_", val).strip()
    return (val or "unknown")[:253]


class EventQueue:
    """Ghi nhận sự kiện vào SQLite và đẩy theo lô lên server khi trực tuyến."""

    def __init__(
        self,
        cache: SQLiteCache,
        client: ServerClient,
        *,
        policy_id_provider: Callable[[], str],
        flush_interval_sec: int = 15,
        max_batch: int = 500,
        max_queue: int = 10000,
        on_revoked: Callable[[], None] | None = None,
    ) -> None:
        self.cache = cache
        self.client = client
        self._policy_id_provider = policy_id_provider
        self.flush_interval_sec = max(2, int(flush_interval_sec))
        self.max_batch = max(1, min(500, int(max_batch)))
        self.max_queue = max(100, int(max_queue))
        self._on_revoked = on_revoked

        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None

    def enqueue(
        self,
        event_type: str,
        subject: str,
        *,
        duration_sec: int = 0,
        ts: datetime | None = None,
        policy_id: str | None = None,
    ) -> str | None:
        """Thêm một sự kiện vào hàng đợi SQLite (an toàn khi offline)."""
        if event_type not in VALID_EVENT_TYPES:
            raise ValueError(f"Loại sự kiện không hợp lệ: {event_type!r}")

        creds = self.client.credentials
        if creds is None:
            return None

        skew = self.cache.get_clock_skew_sec()
        now_utc = ts or datetime.now(timezone.utc)
        if now_utc.tzinfo is None:
            now_utc = now_utc.replace(tzinfo=timezone.utc)
        # Bù lệch đồng hồ (skew dương nghĩa là đồng hồ máy trẻ chạy nhanh hơn server -> trừ đi)
        adjusted = now_utc - timedelta(seconds=skew)

        event_id = uuid.uuid4().hex
        pid = (policy_id or self._policy_id_provider() or "v0")[:64]
        payload = {
            "event_id": event_id,
            "ts": adjusted.replace(tzinfo=None).isoformat() + "Z",
            "device_id": creds.device_id,
            "child_id": creds.child_id,
            "type": event_type,
            "subject": sanitize_subject(subject),
            "duration_sec": max(0, min(86400, int(duration_sec))),
            "policy_id": pid,
        }
        self.cache.enqueue_event(event_id, payload, max_queue=self.max_queue)
        if self.cache.pending_event_count() >= self.max_batch:
            self._wake.set()
        return event_id

    def flush_once(self) -> dict[str, int] | None:
        """Đẩy tối đa một lô sự kiện lên `POST /events/batch`. Trả thống kê hoặc None nếu không có/lỗi."""
        creds = self.client.credentials
        if creds is None:
            return None
        rows = self.cache.peek_events(limit=self.max_batch)
        if not rows:
            return {"accepted": 0, "duplicates": 0, "rejected": 0}

        # Loại bỏ trước các sự kiện cũ còn sót lại từ lần ghép đôi trước (tránh kẹt lỗi 403 vĩnh viễn)
        stale_ids = [
            rid for rid, payload in rows
            if payload.get("device_id") != creds.device_id or payload.get("child_id") != creds.child_id
        ]
        if stale_ids:
            self.cache.delete_events(stale_ids)
            stale_set = set(stale_ids)
            rows = [(rid, payload) for rid, payload in rows if rid not in stale_set]
            log.warning(
                "Đã loại bỏ %d sự kiện cũ không khớp device_id/child_id hiện tại khỏi hàng đợi (tránh lỗi 403).",
                len(stale_ids),
            )
            if not rows:
                return {"accepted": 0, "duplicates": 0, "rejected": len(stale_ids)}

        row_ids = [rid for rid, _ in rows]
        events = [payload for _, payload in rows]
        try:
            result = self.client.send_events_batch(events)
        except DeviceRevokedError:
            log.warning("Thiết bị đã bị gỡ khi gửi sự kiện.")
            if self._on_revoked:
                self._on_revoked()
            return None
        except httpx.HTTPStatusError as exc:
            status_code = exc.response.status_code
            if status_code == 403:
                dropped = self.cache.prune_stale_events(creds.device_id, creds.child_id)
                log.error(
                    "Server trả về 403 Forbidden cho POST /events/batch (%s). Đã dọn %d sự kiện lệch device_id/child_id.",
                    exc.response.text[:200],
                    dropped,
                )
            else:
                log.warning("POST /events/batch thất bại (HTTP %d): %s", status_code, exc.response.text[:200])
            return None
        except Exception as exc:
            log.debug("Chưa thể gửi lô %d sự kiện (giữ trong hàng đợi ngoại tuyến): %s", len(events), exc)
            return None

        self.cache.delete_events(row_ids)
        self.cache.touch_online()
        log.debug(
            "Đã đồng bộ %d sự kiện: accepted=%s duplicates=%s rejected=%s",
            len(events),
            result.get("accepted"),
            result.get("duplicates"),
            result.get("rejected"),
        )
        return result

    def flush_all(self) -> int:
        """Đẩy sạch toàn bộ hàng đợi theo từng lô (dùng khi sắp tắt service)."""
        total = 0
        while True:
            rows = self.cache.peek_events(limit=self.max_batch)
            if not rows:
                break
            res = self.flush_once()
            if res is None:
                break
            total += int(res.get("accepted", 0))
        return total

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="ogk-event-queue", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread:
            self._thread.join(timeout=5.0)

    def _run(self) -> None:
        while not self._stop.is_set():
            self._wake.wait(timeout=self.flush_interval_sec)
            self._wake.clear()
            if self._stop.is_set():
                break
            # Gửi liên tục nếu còn nhiều hơn 1 batch
            while not self._stop.is_set():
                pending = self.cache.pending_event_count()
                if pending == 0:
                    break
                res = self.flush_once()
                if res is None or pending <= self.max_batch:
                    break
