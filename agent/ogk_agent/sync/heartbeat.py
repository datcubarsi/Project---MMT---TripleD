"""Gửi nhịp tim định kỳ (mỗi 60 giây) lên `POST /heartbeat`.

Nhiệm vụ:
- Báo cáo `policy_version`, `used_today_sec`, `locked`, `agent_version`, `agent_time`.
- Nhận `server_time`, `clock_skew_sec`, `policy_version`, và danh sách `commands` đang chờ.
- Tự động kéo `GET /policy/device?version=...` khi phát hiện lệch phiên bản chính sách.
- Xử lý lệnh nhận qua heartbeat (chống trùng bằng `processed_commands`) và gọi `POST /commands/{id}/ack`.
"""
from __future__ import annotations

import logging
import threading
from datetime import datetime, timezone
from typing import Any, Callable

from ogk_agent import __version__
from ogk_agent.storage.sqlite_cache import SQLiteCache
from ogk_agent.sync.client import DeviceRevokedError, ServerClient

log = logging.getLogger("ogk_agent.heartbeat")


class HeartbeatWorker:
    """Luồng nền gửi nhịp tim định kỳ và đồng bộ chính sách/lệnh dự phòng cho WebSocket."""

    def __init__(
        self,
        cache: SQLiteCache,
        client: ServerClient,
        *,
        status_provider: Callable[[], dict[str, Any]],
        on_policy_fetched: Callable[[dict[str, Any]], bool],
        on_command: Callable[[dict[str, Any]], None],
        on_revoked: Callable[[], None] | None = None,
        on_purge_cache: Callable[[str | None], None] | None = None,
        on_beat: Callable[[], None] | None = None,
        on_server_time: Callable[[datetime], None] | None = None,
        on_policy_tamper: Callable[[dict[str, Any]], None] | None = None,
        on_policy_valid: Callable[[], None] | None = None,
        interval_sec: int = 60,
    ) -> None:
        self.cache = cache
        self.client = client
        self._status_provider = status_provider
        self._on_policy_fetched = on_policy_fetched
        self._on_command = on_command
        self._on_revoked = on_revoked
        self._on_purge_cache = on_purge_cache
        self._on_beat = on_beat
        self._on_server_time = on_server_time
        self._on_policy_tamper = on_policy_tamper
        self._on_policy_valid = on_policy_valid
        self.interval_sec = max(5, int(interval_sec))

        self._stop = threading.Event()
        self._wake = threading.Event()
        self._sync_lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self.online: bool = False

    def sync_policy(self, force: bool = False) -> bool:
        """Tải policy mới từ `GET /policy/device` nếu phiên bản local cũ hơn (hoặc khi force=True)."""
        if not self.client.is_enrolled:
            return False
        with self._sync_lock:
            status = self._status_provider()
            cur_ver = None if force else status.get("policy_version")
            try:
                resp = self.client.fetch_policy(current_version=cur_ver)
            except DeviceRevokedError:
                self._handle_revoked()
                return False
            except Exception as exc:
                log.warning("Không thể tải policy từ server: %s", exc)
                return False

            if resp.get("up_to_date"):
                return True
            if resp.get("tampered"):
                alert = resp.get("tamper_alert") if isinstance(resp.get("tamper_alert"), dict) else {}
                log.error(
                    "CẢNH BÁO: Chữ ký policy KHÔNG HỢP LỆ (version=%s, changed_fields=%s)! Từ chối áp dụng.",
                    resp.get("version"),
                    alert.get("changed_fields"),
                )
                self._on_policy_fetched(resp)
                if self._on_policy_tamper:
                    self._on_policy_tamper(alert)
                return False
            ok = self._on_policy_fetched(resp)
            if ok:
                log.info("Đã cập nhật policy mới version=%s", resp.get("version"))
            else:
                log.error("Từ chối policy version=%s do xác thực HMAC thất bại!", resp.get("version"))
            return ok

    def beat_once(self) -> dict[str, Any] | None:
        """Thực hiện một chu kỳ heartbeat ngay lập tức."""
        if not self.client.is_enrolled:
            return None

        status = self._status_provider()
        local_ver = int(status.get("policy_version", 0))
        agent_time = datetime.now(timezone.utc).replace(tzinfo=None).isoformat() + "Z"

        try:
            resp = self.client.send_heartbeat(
                policy_version=local_ver,
                used_today_sec=int(status.get("used_today_sec", 0)),
                locked=bool(status.get("locked", False)),
                agent_version=__version__,
                agent_time=agent_time,
                tray_visible=status.get("tray_visible"),
                monitoring_active=status.get("monitoring_active"),
                tray_reason=status.get("tray_reason"),
            )
        except DeviceRevokedError:
            self.online = False
            self._handle_revoked()
            return None
        except Exception as exc:
            self.online = False
            log.debug("Heartbeat thất bại (có thể đang mất mạng): %s", exc)
            return None

        self.online = True
        server_time_raw = resp.get("server_time")
        self.cache.touch_online(server_time_raw)
        if server_time_raw and self._on_server_time:
            try:
                srv_dt = datetime.fromisoformat(str(server_time_raw).rstrip("Z")).replace(tzinfo=timezone.utc)
                self._on_server_time(srv_dt)
            except Exception as exc:
                log.debug("Không phân tích được server_time=%r: %s", server_time_raw, exc)
                if resp.get("clock_skew_sec") is not None:
                    self.cache.set_clock_skew_sec(int(resp["clock_skew_sec"]))
        elif resp.get("clock_skew_sec") is not None:
            self.cache.set_clock_skew_sec(int(resp["clock_skew_sec"]))

        # Đồng bộ yêu cầu xóa dữ liệu trẻ nếu có khi agent từng offline
        purge_before = resp.get("purge_before")
        if purge_before and self._on_purge_cache:
            last_purged = self.cache.get_meta("last_purged_at")
            if str(purge_before) != str(last_purged or ""):
                self._on_purge_cache(str(purge_before))

        # Kiểm tra cảnh báo chỉnh sửa policy trái phép (chữ ký HMAC không hợp lệ trong DB)
        if resp.get("policy_tampered"):
            alert = resp.get("policy_tamper_alert") if isinstance(resp.get("policy_tamper_alert"), dict) else {}
            log.error(
                "CẢNH BÁO: Server phát hiện chữ ký policy KHÔNG HỢP LỆ trong DB (changed_fields=%s)! Giữ nguyên bản hợp lệ.",
                alert.get("changed_fields"),
            )
            if self._on_policy_tamper:
                self._on_policy_tamper(alert)
            self.sync_policy(force=True)
        else:
            if resp.get("policy_tampered") is False and self._on_policy_valid:
                self._on_policy_valid()
            # Kiểm tra lệch phiên bản policy
            server_ver = resp.get("policy_version")
            if server_ver is not None and int(server_ver) != local_ver:
                self.sync_policy(force=False)

        if self._on_beat:
            try:
                self._on_beat()
            except Exception as exc:
                log.debug("Lỗi callback on_beat: %s", exc)

        # Xử lý các lệnh đang chờ (kênh dự phòng khi WebSocket ngắt)
        for cmd in resp.get("commands") or []:
            cmd_id = cmd.get("id")
            if not cmd_id:
                continue
            if not self.cache.is_command_processed(cmd_id):
                try:
                    self._on_command(cmd)
                    self.cache.mark_command_processed(cmd_id, str(cmd.get("command", "")))
                except Exception as exc:
                    log.exception("Lỗi thực thi lệnh %s từ heartbeat: %s", cmd_id, exc)
                    continue
            try:
                self.client.ack_command(cmd_id)
            except Exception as exc:
                log.debug("Chưa gửi được ack cho lệnh %s: %s", cmd_id, exc)

        return resp

    def trigger_now(self) -> None:
        self._wake.set()

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="ogk-heartbeat", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread:
            self._thread.join(timeout=5.0)

    def _handle_revoked(self) -> None:
        log.warning("Server báo thiết bị đã bị gỡ (revoked).")
        if self._on_revoked:
            self._on_revoked()

    def _run(self) -> None:
        # Gửi nhịp tim đầu tiên ngay khi khởi động
        while not self._stop.is_set():
            self.beat_once()
            self._wake.wait(timeout=self.interval_sec)
            self._wake.clear()
