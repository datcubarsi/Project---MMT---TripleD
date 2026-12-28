"""Windows Service chính của OGK Agent, bộ điều phối `AgentRuntime`, Local IPC và CLI debug.

Hỗ trợ 2 chế độ vận hành:
1. Windows Service thật qua `pywin32` (`install` / `start` / `stop` / `remove`).
2. Chế độ console (`python -m ogk_agent.service run` / `enroll` / `tray` / `transparency`) để cài đặt & debug.
"""
from __future__ import annotations

import argparse
import collections
import getpass
import http.server
import json
import logging
import signal
import sys
import threading
import time
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

import httpx

from ogk_agent import __version__
from ogk_agent.config import AgentConfig, load_config
from ogk_agent.dns_proxy.blocklist import BlocklistManager, DomainDecision
from ogk_agent.dns_proxy.dns_guard import BrowserDoHPolicyHelper
from ogk_agent.dns_proxy.http_proxy import LocalHTTPProxy
from ogk_agent.dns_proxy.proxy import LocalDNSProxy
from ogk_agent.dns_proxy.safesearch import SafeSearchEnforcer
from ogk_agent.enforcer.app_control import AppController
from ogk_agent.enforcer.policy import PolicyEnforcer
from ogk_agent.enforcer.quota import QuotaEnforcer
from ogk_agent.security.acl import restrict_directory_acl
from ogk_agent.security.dpapi import CredentialStore
from ogk_agent.storage.sqlite_cache import SQLiteCache
from ogk_agent.sync.client import ServerClient
from ogk_agent.sync.heartbeat import HeartbeatWorker
from ogk_agent.sync.offline_queue import EventQueue
from ogk_agent.sync.websocket import WebSocketWorker
from ogk_agent.tray_ui.block_dialog import explain_block_reason, launch_block_dialog_async

log = logging.getLogger("ogk_agent.service")


class _LocalIPCServer:
    """HTTP server nhẹ chỉ lắng nghe trên loopback `127.0.0.1` để Tray UI (Session 1) nói chuyện với Service (Session 0)."""

    def __init__(self, runtime: "AgentRuntime", host: str, port: int) -> None:
        self.runtime = runtime
        self.host = host
        self.port = int(port)
        self._server: http.server.ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> bool:
        runtime = self.runtime

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:  
                return  

            def _send_json(self, code: int, payload: Any) -> None:
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self) -> None: 
                path = urlparse(self.path).path
                if path == "/status":
                    self._send_json(200, runtime.get_status_snapshot())
                elif path == "/policy":
                    self._send_json(200, runtime.get_transparency_snapshot())
                elif path == "/notifications":
                    self._send_json(200, {"items": runtime.drain_notifications()})
                elif path == "/requests":
                    try:
                        reqs = runtime.client.get_my_requests() if runtime.client.is_enrolled else []
                        self._send_json(200, {"items": reqs})
                    except Exception as exc:
                        self._send_json(502, {"error": f"Không tải được danh sách yêu cầu: {exc}"})
                elif path == "/tasks":
                    try:
                        tasks = runtime.list_my_tasks()
                        self._send_json(200, {"items": tasks})
                    except Exception as exc:
                        self._send_json(502, {"error": f"Không tải được danh sách nhiệm vụ: {exc}"})
                else:
                    self._send_json(404, {"error": "Not found"})

            def do_POST(self) -> None: 
                path = urlparse(self.path).path
                if path == "/sync":
                    length = int(self.headers.get("Content-Length", "0"))
                    if length > 0:
                        self.rfile.read(min(length, 16384))
                    ok = runtime.heartbeat.sync_policy(force=False)
                    self._send_json(
                        200,
                        {
                            "ok": ok,
                            "policy_version": runtime.policy.version,
                            "age_group": runtime.policy.age_group,
                            "daily_limit_min": runtime.policy.daily_limit_min,
                        },
                    )
                    return

                if path == "/enroll":
                    try:
                        length = int(self.headers.get("Content-Length", "0"))
                        raw = self.rfile.read(min(length, 16384)) if length > 0 else b"{}"
                        body = json.loads(raw.decode("utf-8")) if raw.strip() else {}
                        status_snap = runtime.enroll_device(
                            code=str(body.get("code", "")),
                            device_name=body.get("device_name"),
                            server_url=body.get("server_url"),
                        )
                        self._send_json(200, status_snap)
                    except ValueError as exc:
                        self._send_json(400, {"error": str(exc)})
                    except RuntimeError as exc:
                        self._send_json(409, {"error": str(exc)})
                    except httpx.HTTPStatusError as exc:
                        try:
                            detail = exc.response.json().get("detail", exc.response.text)
                        except Exception:
                            detail = exc.response.text
                        self._send_json(exc.response.status_code, {"error": str(detail)})
                    except httpx.RequestError as exc:
                        self._send_json(502, {"error": f"Không kết nối được tới server: {exc}"})
                    except Exception as exc:
                        self._send_json(500, {"error": str(exc)})
                    return

                if path == "/requests":
                    try:
                        length = int(self.headers.get("Content-Length", "0"))
                        raw = self.rfile.read(min(length, 16384))
                        body = json.loads(raw.decode("utf-8"))
                        created = runtime.submit_child_request(
                            req_type=str(body.get("type", "")),
                            subject=body.get("subject"),
                            minutes=body.get("minutes"),
                            message=body.get("message"),
                        )
                        self._send_json(201, created)
                    except Exception as exc:
                        self._send_json(400, {"error": str(exc)})
                    return

                if path.startswith("/tasks/") and path.endswith("/complete"):
                    task_id = path[len("/tasks/"):-len("/complete")].strip("/")
                    if not task_id or "/" in task_id:
                        self._send_json(404, {"error": "Not found"})
                        return
                    try:
                        length = int(self.headers.get("Content-Length", "0"))
                        raw = self.rfile.read(min(length, 16384)) if length > 0 else b"{}"
                        body = json.loads(raw.decode("utf-8")) if raw.strip() else {}
                        updated = runtime.complete_child_task(
                            task_id,
                            child_note=body.get("child_note"),
                        )
                        self._send_json(200, updated)
                    except Exception as exc:
                        self._send_json(400, {"error": str(exc)})
                    return

                if path == "/tray/heartbeat":
                    try:
                        length = int(self.headers.get("Content-Length", "0"))
                        raw = self.rfile.read(min(length, 16384)) if length > 0 else b"{}"
                        body = json.loads(raw.decode("utf-8")) if raw.strip() else {}
                        runtime.handle_tray_heartbeat(
                            visible=bool(body.get("visible", True)),
                            error=body.get("error"),
                        )
                        self._send_json(
                            200,
                            {
                                "tray_visible": runtime.tray_visible,
                                "monitoring_suspended": runtime.monitoring_suspended,
                                "reason": runtime.monitoring_paused_reason,
                            },
                        )
                    except Exception as exc:
                        self._send_json(400, {"error": str(exc)})
                    return

                self._send_json(404, {"error": "Not found"})

        try:
            self._server = http.server.ThreadingHTTPServer((self.host, self.port), Handler)
            self.port = self._server.server_address[1]
        except OSError as exc:
            log.warning("Không thể mở Local IPC tại %s:%d (%s)", self.host, self.port, exc)
            return False

        self._thread = threading.Thread(target=self._server.serve_forever, name="ogk-ipc", daemon=True)
        self._thread.start()
        log.info("Local IPC lắng nghe tại http://%s:%d", self.host, self.port)
        return True

    def stop(self) -> None:
        if self._server is not None:
            try:
                self._server.shutdown()
                self._server.server_close()
            except Exception:
                pass
            self._server = None
        if self._thread:
            self._thread.join(timeout=3.0)
            self._thread = None


class AgentRuntime:
    """Bộ điều phối trung tâm kết nối toàn bộ các module của OGK Agent."""

    def __init__(
        self,
        config: AgentConfig,
        *,
        machine_dpapi: bool = False,
        http_transport: Any | None = None,
    ) -> None:
        self.config = config
        self._machine_dpapi = machine_dpapi
        self.cache = SQLiteCache(config.db_path)
        self.cred_store = CredentialStore(config.credentials_path, machine_scope=machine_dpapi)
        self.client = ServerClient(config, self.cred_store, transport=http_transport)

        self._notif_lock = threading.Lock()
        self._notifications: collections.deque[dict[str, Any]] = collections.deque(maxlen=50)
        self._tasks_lock = threading.Lock()
        self._tasks_cache: list[dict[str, Any]] = []
        self._last_tamper_notif_key: str = ""
        self._stop_event = threading.Event()
        self.revoked: bool = False
        self._tray_lock = threading.RLock()
        self._tray_visible: bool = True
        self._tray_suspended: bool = False
        self._tray_suspend_reason: str | None = None
        self._tray_watchdog_armed: bool = bool(config.require_tray_watchdog)
        self._tray_last_heartbeat_mono: float | None = None
        self._tray_watchdog_thread: threading.Thread | None = None

        # 1. Chính sách
        self.policy = PolicyEnforcer(self.cache)

        # 2. Hàng đợi sự kiện ngoại tuyến
        self.event_queue = EventQueue(
            self.cache,
            self.client,
            policy_id_provider=lambda: self.policy.policy_id,
            flush_interval_sec=config.event_flush_interval_sec,
            max_batch=config.events_max_batch,
            max_queue=config.events_max_queue,
            on_revoked=self.handle_revoked,
        )

        # 3. Bộ lọc DNS + SafeSearch
        self.blocklist = BlocklistManager(
            categories_csv=config.categories_csv,
            doh_endpoints_txt=config.doh_endpoints_txt,
            block_doh=config.block_doh,
        )
        self.safesearch = SafeSearchEnforcer(
            enabled=config.safesearch_enabled,
            upstream_dns=config.upstream_dns,
        )

        # 4. Hạn mức & Khóa thiết bị
        self.quota = QuotaEnforcer(
            self.cache,
            self.policy,
            tick_sec=config.quota_tick_sec,
            idle_threshold_sec=config.idle_threshold_sec,
            grace_period_sec=config.grace_period_sec,
            lock_grace_sec=config.quota_lock_grace_sec,
            enforce_os_lock=config.enforce_os_lock,
            on_event=self._emit_event,
            on_notify=self.push_notification,
            on_exhausted_categories=self._on_exhausted_categories,
            on_clock_tamper=self._on_clock_tamper,
        )

        # 5. Kiểm soát ứng dụng
        app_cat_ttl = max(6.0, float(config.app_scan_interval_sec) * 2.5)
        self.app_control = AppController(
            scan_interval_sec=config.app_scan_interval_sec,
            enforce_kill=config.enforce_app_kill,
            on_event=self._emit_event,
            on_blocked=self._on_app_blocked,
            on_category_activity=lambda cat: self.quota.record_category_activity(cat, ttl_sec=app_cat_ttl),
        )

        # 6. DNS Proxy cục bộ (+ DNSBypassGuard chống đổi DNS sang 8.8.8.8) & HTTP/HTTPS Proxy tùy chọn
        self.dns_proxy = LocalDNSProxy(
            self.blocklist,
            self.safesearch,
            host=config.dns_host,
            port=config.dns_port,
            upstream_dns=config.upstream_dns,
            configure_system_dns=config.configure_system_dns,
            lock_system_dns=config.lock_system_dns,
            enforce_dns_guard=config.enforce_dns_guard,
            on_domain_allowed=self._on_domain_allowed,
            on_domain_blocked=self._on_domain_blocked,
            on_dns_tamper=self._on_dns_tamper,
        )
        self.http_proxy = LocalHTTPProxy(
            self.blocklist,
            host=config.dns_host,
            port=config.http_proxy_port,
            blocked_url_paths=config.blocked_url_paths,
            on_blocked=self._on_domain_blocked,
        )

        # Kết nối phân phối policy xuống các module thực thi
        self.policy.subscribe(self._on_policy_updated)

        # 7. Đồng bộ Heartbeat & WebSocket
        self.heartbeat = HeartbeatWorker(
            self.cache,
            self.client,
            status_provider=self._heartbeat_status,
            on_policy_fetched=self._apply_fetched_policy,
            on_command=self.handle_command,
            on_revoked=self.handle_revoked,
            on_purge_cache=self.handle_purge_cache,
            on_beat=self._on_heartbeat_tick,
            on_server_time=self.policy.sync_server_time,
            on_policy_tamper=self._on_policy_tamper,
            on_policy_valid=self._on_policy_valid,
            interval_sec=config.heartbeat_interval_sec,
        )
        self.websocket = WebSocketWorker(
            config,
            self.cache,
            self.client,
            on_command=self.handle_command,
            on_policy_changed=lambda _ver: self.heartbeat.sync_policy(force=False),
            on_revoked=self.handle_revoked,
            on_sync_requested=self.heartbeat.trigger_now,
            on_task_updated=self._on_task_updated,
            on_purge_cache=self.handle_purge_cache,
        )

        # 8. Local IPC cho Tray UI
        self.ipc = _LocalIPCServer(self, config.ipc_host, config.ipc_port)

    # ---------- Callbacks nội bộ ----------

    def _emit_event(self, event_type: str, subject: str, duration_sec: int = 0) -> None:
        self.event_queue.enqueue(event_type, subject, duration_sec=duration_sec)

    def push_notification(self, title: str, body: str, **extra: Any) -> None:
        item: dict[str, Any] = {
            "ts": datetime.now(timezone.utc).replace(tzinfo=None).isoformat() + "Z",
            "title": title,
            "body": body,
        }
        if extra:
            item.update(extra)
        with self._notif_lock:
            self._notifications.append(item)

    def drain_notifications(self) -> list[dict[str, Any]]:
        with self._notif_lock:
            items = list(self._notifications)
            self._notifications.clear()
            return items

    def _sync_pause_enforcers(self) -> None:
        with self._tray_lock:
            tray_suspended = self._tray_suspended
        paused_all = self.policy.is_paused or tray_suspended
        self.dns_proxy.set_paused(paused_all)
        self.http_proxy.set_paused(paused_all)
        self.app_control.set_paused(paused_all)
        self.quota.set_external_pause(tray_suspended)

    @property
    def tray_visible(self) -> bool:
        with self._tray_lock:
            return self._tray_visible

    @property
    def monitoring_suspended(self) -> bool:
        with self._tray_lock:
            return self._tray_suspended

    @property
    def monitoring_paused_reason(self) -> str | None:
        with self._tray_lock:
            return self._tray_suspend_reason

    def _set_tray_suspended(self, suspended: bool, *, reason: str | None = None) -> bool:
        with self._tray_lock:
            was = self._tray_suspended
            new_suspended = bool(suspended)
            changed = new_suspended != was
            self._tray_suspended = new_suspended
            self._tray_visible = not new_suspended
            if not new_suspended:
                self._tray_suspend_reason = None
            elif not was:
                self._tray_suspend_reason = reason or "tray_lost"
        self._sync_pause_enforcers()
        if changed:
            if self._tray_suspended:
                log.warning(
                    "Mất biểu tượng hoặc tín hiệu Open Pact (%s) -> TỰ TẠM DỪNG GIÁM SÁT.",
                    reason or "tray_lost",
                )
                self.push_notification(
                    "Đã tạm dừng giám sát",
                    "Mất biểu tượng khay OpenPact — hệ thống tự tạm dừng giám sát cho đến khi biểu tượng hiển thị trở lại.",
                    kind="tray_suspended",
                )
            else:
                log.info("Biểu tượng Tray UI đã hiển thị trở lại (%s) -> TIẾP TỤC GIÁM SÁT.", reason or "tray_restored")
                self.push_notification(
                    "OpenPact đã hoạt động trở lại",
                    "Biểu tượng khay đã hiển thị trở lại, tiếp tục thực thi quy tắc đồng hành và bảo vệ.",
                    kind="tray_restored",
                )
        if changed and self.client.is_enrolled:
            try:
                self.client.report_tray_status(
                    tray_visible=not self._tray_suspended,
                    monitoring_active=not self._tray_suspended,
                    reason=reason or ("tray_restored" if not self._tray_suspended else "tray_lost"),
                )
            except Exception as exc:
                log.debug("Chưa gửi ngay được trạng thái Tray lên Server (sẽ đồng bộ qua Heartbeat): %s", exc)
        return changed

    def handle_tray_heartbeat(self, *, visible: bool, error: str | None = None) -> None:
        now_m = time.monotonic()
        with self._tray_lock:
            self._tray_watchdog_armed = True
            self._tray_last_heartbeat_mono = now_m
        if not visible:
            self._set_tray_suspended(True, reason=error or "tray_icon_error")
        else:
            if self.monitoring_suspended or not self.tray_visible:
                self._set_tray_suspended(False, reason="tray_restored")

    def check_tray_watchdog(self, now_mono: float | None = None) -> bool:
        now_m = time.monotonic() if now_mono is None else float(now_mono)
        with self._tray_lock:
            if not self._tray_watchdog_armed or self._tray_suspended or self._tray_last_heartbeat_mono is None:
                return False
            elapsed = now_m - self._tray_last_heartbeat_mono
            if elapsed <= float(self.config.tray_watchdog_timeout_sec):
                return False
        self._set_tray_suspended(True, reason="tray_signal_timeout")
        return True

    def _tray_watchdog_loop(self) -> None:
        while not self._stop_event.wait(timeout=2.0):
            try:
                self.check_tray_watchdog()
            except Exception as exc:
                log.debug("Lỗi kiểm tra Tray Watchdog: %s", exc)

    def _on_heartbeat_tick(self) -> None:
        self._sync_pause_enforcers()
        if self.config.lock_system_dns:
            self.dns_proxy.verify_system_dns()

    def _on_policy_updated(self, data: dict[str, Any], version: int) -> None:
        self.blocklist.update_policy(data)
        self.dns_proxy.clear_cache()
        self.app_control.update_policy(data)
        self._sync_pause_enforcers()
        log.info("Đã phân phối chính sách version=%d xuống DNS Proxy & App Control.", version)

    def _apply_fetched_policy(self, resp: dict[str, Any]) -> bool:
        creds = self.client.credentials
        if creds is None:
            return False
        return self.policy.apply_remote_policy(resp, creds.device_key)

    def _on_policy_tamper(self, alert: dict[str, Any]) -> None:
        normalized = {
            "tampered": True,
            "reason": alert.get("reason") or "invalid_signature",
            "message": str(
                alert.get("message")
                or "Chữ ký HMAC của policy KHÔNG HỢP LỆ! Có người đã chỉnh sửa policy trái phép."
            ),
            "changed_fields": list(alert.get("changed_fields") or []),
            "valid_version": alert.get("valid_version", self.policy.version),
            "tampered_version": alert.get("tampered_version"),
            "detected_at": alert.get("detected_at"),
        }
        self.policy.record_tamper_alert(normalized)
        key = f"{normalized['detected_at']}|{normalized['tampered_version']}|{','.join(str(x) for x in normalized['changed_fields'])}"
        if key != self._last_tamper_notif_key:
            self._last_tamper_notif_key = key
            log.error(
                "CẢNH BÁO BẢO MẬT: Chữ ký policy KHÔNG HỢP LỆ! Các mục bị sửa: %s (giữ nguyên policy v%s).",
                normalized["changed_fields"],
                normalized["valid_version"],
            )
            self.push_notification(
                "Cảnh báo: Chữ ký policy không hợp lệ!",
                normalized["message"],
                kind="policy_tamper",
                alert=normalized,
            )

    def _on_policy_valid(self) -> None:
        if self.policy.tamper_alert is not None:
            self.policy.clear_tamper_alert()
            self._last_tamper_notif_key = ""

    def _on_domain_allowed(self, domain: str, category: str) -> None:
        self.event_queue.enqueue("domain_query", domain, duration_sec=0)
        self.quota.record_category_activity(category)

    def _describe_domain_block(self, reason: str) -> tuple[str, str]:
        if reason == "doh_bypass":
            return "Điểm cuối DNS-over-HTTPS bị chặn để tránh vượt bộ lọc", "Hệ thống an toàn mạng OpenPact"
        if reason == "blocked_domain":
            return "Tên miền nằm trong danh sách chặn", "Phụ huynh đặt ra quy tắc này"
        if reason.startswith("category:"):
            return "Thuộc nhóm nội dung đang chặn", f"Phụ huynh · Chính sách nhóm {self.policy.age_label}"
        if reason.startswith("budget_exceeded:"):
            return f"Đã hết thời gian cho phép hôm nay ({reason.split(':', 1)[1]})", "Phụ huynh đặt ra quy tắc này"
        return reason, "Phụ huynh / OpenPact"

    @staticmethod
    def _describe_app_block(reason: str) -> tuple[str, str]:
        if reason == "blocked_app_sha256":
            return "Ứng dụng nằm trong danh sách chặn", "Phụ huynh đặt ra quy tắc này"
        if reason == "blocked_app_name":
            return "Ứng dụng nằm trong danh sách chặn", "Phụ huynh đặt ra quy tắc này"
        if reason == "not_in_allowlist":
            return "Chưa nằm trong danh sách ứng dụng được phép", "Phụ huynh đặt ra quy tắc này"
        return reason, "Phụ huynh"

    def _on_domain_blocked(self, domain: str, decision: DomainDecision) -> None:
        self.event_queue.enqueue("blocked_domain", domain, duration_sec=0)
        reason_txt, owner_txt = self._describe_domain_block(decision.reason)
        self.cache.record_block("domain", domain, f"{reason_txt} · {owner_txt}")
        if decision.reason != "doh_bypass":
            self.push_notification(
                "Trang web đã bị chặn",
                f"{domain} bị chặn ({reason_txt}). Người đặt luật: {owner_txt}. Em có thể báo chặn nhầm trong Màn hình minh bạch.",
                kind="block_alert",
            )

    def _on_app_blocked(self, name: str, reason: str) -> None:
        reason_txt, owner_txt = self._describe_app_block(reason)
        self.cache.record_block("app", name, f"{reason_txt} · {owner_txt}")
        short_reason, _ = explain_block_reason(reason)
        dialog_shown = False
        # Ở chế độ console (Session người dùng), mở thẳng cửa sổ giải thích lý do; ở Service (Session 0), TrayApp sẽ mở
        if self.config.show_block_dialog and not self._machine_dpapi:
            dialog_shown = launch_block_dialog_async(
                name,
                reason,
                ipc_url=f"http://{self.config.ipc_host}:{self.ipc.port}",
            )
        self.push_notification(
            f"Đã chặn ứng dụng: {name}",
            f"{short_reason} — Lý do: {reason_txt}. Người đặt luật: {owner_txt}.",
            kind="app_blocked",
            app=name,
            reason=reason,
            dialog_shown=dialog_shown,
        )

    def handle_purge_cache(self, purged_at: str | None = None) -> None:
        """Xóa toàn bộ bộ đệm hoạt động cục bộ khi phụ huynh bấm 'Xóa toàn bộ dữ liệu của con tôi' (F3)."""
        if purged_at:
            self.cache.set_meta("last_purged_at", str(purged_at))
        counts = self.cache.purge_child_activity()
        self.quota.reload_from_cache()
        log.info("Đã xóa bộ đệm hoạt động cục bộ trên Agent: %s", counts)
        self.push_notification(
            "Đã xóa lịch sử hoạt động",
            "Phụ huynh đã xóa toàn bộ lịch sử hoạt động cũ trên máy chủ và thiết bị này.",
        )

    def _on_dns_tamper(self, adapter_name: str, rogue_servers: list[str]) -> None:
        rogues_str = "_".join(rogue_servers)[:100]
        self.event_queue.enqueue("blocked_domain", f"dns_tamper_{rogues_str}", duration_sec=0)
        self.cache.record_block("system", f"dns:{adapter_name}", f"dns_tamper:{','.join(rogue_servers)}")
        self.push_notification(
            "Đã khôi phục DNS an toàn",
            f"Phát hiện DNS của {adapter_name} bị đổi sang {', '.join(rogue_servers)}. Hệ thống đã tự khôi phục về bộ lọc OpenPact.",
        )

    def _on_exhausted_categories(self, categories: set[str]) -> None:
        self.blocklist.set_exhausted_categories(categories)
        self.dns_proxy.clear_cache()
        self.app_control.set_exhausted_categories(categories)

    def _on_clock_tamper(self, _delta_sec: int) -> None:
        if hasattr(self, "heartbeat"):
            self.heartbeat.trigger_now()

    def _heartbeat_status(self) -> dict[str, Any]:
        q = self.quota.get_status()
        return {
            "policy_version": self.policy.version,
            "used_today_sec": q["used_today_sec"],
            "locked": q["locked"],
            "tray_visible": self.tray_visible,
            "monitoring_active": not self.monitoring_suspended,
            "tray_reason": self.monitoring_paused_reason,
        }

    # ---------- Xử lý lệnh từ phụ huynh & yêu cầu từ trẻ ----------

    def handle_command(self, cmd: dict[str, Any]) -> None:
        ctype = str(cmd.get("command") or cmd.get("type") or "").strip().lower()
        payload = cmd.get("payload") or {}
        log.info("Thực thi lệnh từ phụ huynh: %s (payload=%s)", ctype, payload)

        if ctype == "lock":
            self.quota.apply_lock("parent_lock")
        elif ctype == "unlock":
            self.quota.apply_unlock()
        elif ctype == "add_time":
            minutes = int(payload.get("minutes") or 15)
            self.quota.apply_add_time(minutes)
        else:
            log.warning("Bỏ qua lệnh không xác định: %r", ctype)

    def submit_child_request(
        self,
        *,
        req_type: str,
        subject: str | None = None,
        minutes: int | None = None,
        message: str | None = None,
    ) -> dict[str, Any]:
        if not self.client.is_enrolled:
            raise RuntimeError("Thiết bị chưa được ghép đôi với tài khoản phụ huynh.")
        created = self.client.create_child_request(
            req_type,
            subject=subject,
            minutes=minutes,
            message=message,
        )
        subj = subject if req_type == "false_block" and subject else f"more_time_{minutes or 15}m"
        self.event_queue.enqueue("unlock_request", subj, duration_sec=0)
        return created

    def enroll_device(
        self,
        *,
        code: str,
        device_name: str | None = None,
        server_url: str | None = None,
    ) -> dict[str, Any]:
        """Ghép đôi thiết bị trực tiếp khi Agent đang chạy (gọi từ UI qua Local IPC)."""
        clean_code = (code or "").strip().upper()
        if len(clean_code) < 6:
            raise ValueError("Mã ghép đôi không hợp lệ (cần mã 8 ký tự từ Phụ huynh).")
        if self.client.is_enrolled:
            raise RuntimeError("Thiết bị đã được ghép đôi rồi. Hãy gỡ liên kết trước nếu muốn ghép lại.")

        clean_name = device_name.strip() if isinstance(device_name, str) and device_name.strip() else None
        clean_url = server_url.strip() if isinstance(server_url, str) and server_url.strip() else None
        creds = self.client.enroll_claim(clean_code, device_name=clean_name, server_url=clean_url)
        self.revoked = False

        if self._machine_dpapi or self.config.enforce_restricted_acl:
            restrict_directory_acl(self.config.data_dir)

        self.cache.prune_stale_events(creds.device_id, creds.child_id)
        cached_pol = self.cache.load_policy()
        if cached_pol is not None and cached_pol.child_id != creds.child_id:
            self.cache.clear_policy()
        if self.client.last_enrolled_age_group:
            self.policy.set_age_group(self.client.last_enrolled_age_group, reset_defaults=True)

        self.heartbeat.sync_policy(force=True)
        self.heartbeat.trigger_now()
        self.push_notification(
            "Ghép đôi thành công!",
            f"Thiết bị {creds.device_name} đã kết nối với tài khoản phụ huynh.",
            kind="enrolled",
        )
        return self.get_status_snapshot()

    def _upsert_cached_task(self, task: dict[str, Any], *, remove: bool = False) -> None:
        tid = task.get("id")
        if not tid:
            return
        with self._tasks_lock:
            remaining = [t for t in self._tasks_cache if t.get("id") != tid]
            if not remove:
                remaining.insert(0, dict(task))
            self._tasks_cache = remaining[:50]

    def _on_task_updated(self, msg: dict[str, Any]) -> None:
        event = str(msg.get("event") or "").strip().lower()
        task = msg.get("task")
        if isinstance(task, dict):
            self._upsert_cached_task(task, remove=(event == "deleted"))
            title = str(task.get("title") or "Nhiệm vụ mới")
            mins = int(task.get("reward_minutes") or 0)
        else:
            title, mins = "Nhiệm vụ mới", 0

        if event == "assigned":
            self.push_notification(
                "Bố/Mẹ vừa giao nhiệm vụ mới",
                f'"{title}" — Hoàn thành để nhận thưởng +{mins} phút!',
            )
        elif event == "rewarded":
            self.push_notification(
                "Nhiệm vụ đã được thưởng giờ!",
                f'Chúc mừng! Bố/Mẹ đã xác nhận "{title}" và thưởng +{mins} phút.',
            )
        elif event == "rejected":
            self.push_notification(
                "Nhiệm vụ cần hoàn thiện thêm",
                f'Bố/Mẹ nhắn "{title}" chưa đạt, con làm thêm rồi báo lại nhé!',
            )

    def list_my_tasks(self) -> list[dict[str, Any]]:
        if not self.client.is_enrolled:
            return []
        try:
            tasks = self.client.get_my_tasks()
            with self._tasks_lock:
                self._tasks_cache = list(tasks)
            return tasks
        except Exception:
            with self._tasks_lock:
                if self._tasks_cache:
                    return list(self._tasks_cache)
            raise

    def complete_child_task(self, task_id: str, *, child_note: str | None = None) -> dict[str, Any]:
        if not self.client.is_enrolled:
            raise RuntimeError("Thiết bị chưa được ghép đôi với tài khoản phụ huynh.")
        updated = self.client.complete_task(task_id, child_note=child_note)
        self._upsert_cached_task(updated)
        return updated

    def handle_revoked(self) -> None:
        if self.revoked:
            return
        self.revoked = True
        log.warning("Thiết bị đã bị gỡ khỏi tài khoản phụ huynh -> xóa khóa bí mật và dừng thực thi.")
        self.push_notification("Thiết bị đã được gỡ", "Phụ huynh đã gỡ liên kết thiết bị này khỏi OpenPact.")
        self.cred_store.clear()
        self.cache.clear_policy()
        self.cache.purge_child_activity()
        self.policy.set_age_group(None, reset_defaults=True)
        self._stop_event.set()

    # ---------- Dữ liệu cho Tray UI / Transparency ----------

    def get_status_snapshot(self) -> dict[str, Any]:
        creds = self.client.credentials
        q = self.quota.get_status()
        tamper_alert = self.policy.tamper_alert
        return {
            "agent_version": __version__,
            "enrolled": creds is not None,
            "revoked": self.revoked,
            "device_id": creds.device_id if creds else None,
            "child_id": creds.child_id if creds else None,
            "device_name": creds.device_name if creds else None,
            "age_group": self.policy.age_group,
            "age_label": self.policy.age_label,
            "daily_limit_min": self.policy.daily_limit_min,
            "paused": self.policy.is_paused or self.monitoring_suspended,
            "parent_paused": self.policy.is_paused,
            "paused_until": self.policy.paused_until_iso,
            "tray_visible": self.tray_visible,
            "monitoring_suspended": self.monitoring_suspended,
            "monitoring_paused_reason": self.monitoring_paused_reason,
            "server_url": creds.server_url if creds else self.config.server_url,
            "online": self.heartbeat.online or self.websocket.connected,
            "ws_connected": self.websocket.connected,
            "policy_version": self.policy.version,
            "policy_tampered": tamper_alert is not None,
            "tamper_alert": tamper_alert,
            "pending_events": self.cache.pending_event_count(),
            "quota": q,
        }

    def get_transparency_snapshot(self) -> dict[str, Any]:
        tamper_alert = self.policy.tamper_alert
        return {
            "version": self.policy.version,
            "updated_at": self.policy.updated_at,
            "age_group": self.policy.age_group,
            "age_label": self.policy.age_label,
            "daily_limit_min": self.policy.daily_limit_min,
            "paused": self.policy.is_paused or self.monitoring_suspended,
            "parent_paused": self.policy.is_paused,
            "paused_until": self.policy.paused_until_iso,
            "tray_visible": self.tray_visible,
            "monitoring_suspended": self.monitoring_suspended,
            "monitoring_paused_reason": self.monitoring_paused_reason,
            "policy_tampered": tamper_alert is not None,
            "tamper_alert": tamper_alert,
            "data": self.policy.data,
            "recent_blocks": self.cache.list_recent_blocks(limit=30),
        }

    # ---------- Vòng đời Start / Stop ----------

    def start(self, *, start_ws: bool = True, start_ipc: bool = True) -> None:
        if self.config.enforce_restricted_acl:
            restrict_directory_acl(self.config.data_dir)
        creds = self.client.credentials
        if creds is None:
            log.warning("Agent chưa ghép đôi! Có thể nhập mã ghép đôi trên giao diện OpenPact hoặc chạy lệnh `enroll`.")
        else:
            stale = self.cache.prune_stale_events(creds.device_id, creds.child_id)
            if stale:
                log.warning("Đã dọn %d sự kiện cũ từ lần ghép đôi trước (tránh lỗi 403 trên POST /events/batch).", stale)
            self.policy.load_cached(creds.device_key)
        self._sync_pause_enforcers()

        self.cache.prune_processed_commands(keep_days=7)

        if self.config.enable_dns_proxy:
            self.dns_proxy.start()
        if self.config.enable_http_proxy:
            self.http_proxy.start()
        self.quota.start()
        self.app_control.start()
        self.event_queue.start()
        self.heartbeat.start()
        if start_ws:
            self.websocket.start()
        if start_ipc:
            self.ipc.start()
            if self.config.require_tray_watchdog:
                with self._tray_lock:
                    self._tray_watchdog_armed = True
                    self._tray_last_heartbeat_mono = time.monotonic()
            self._tray_watchdog_thread = threading.Thread(
                target=self._tray_watchdog_loop, name="ogk-tray-watchdog", daemon=True
            )
            self._tray_watchdog_thread.start()

        self.push_notification(
            "OpenPact đang hoạt động",
            "OpenPact vừa khởi động để đồng hành và bảo vệ em trên máy tính.",
            kind="startup",
        )
        log.info("OGK Agent v%s đã khởi động xong.", __version__)

    def stop(self) -> None:
        log.info("Đang dừng OGK Agent an toàn...")
        self._stop_event.set()
        if self._tray_watchdog_thread:
            self._tray_watchdog_thread.join(timeout=3.0)
            self._tray_watchdog_thread = None
        self.ipc.stop()
        self.websocket.stop()
        self.heartbeat.stop()
        self.app_control.stop()
        self.quota.stop()
        self.http_proxy.stop()
        self.dns_proxy.stop()
        if not self.revoked:
            self.event_queue.flush_all()
        self.event_queue.stop()
        self.client.close()
        self.cache.close()
        log.info("OGK Agent đã dừng hoàn toàn.")

    def wait_forever(self) -> None:
        while not self._stop_event.is_set():
            self._stop_event.wait(timeout=1.0)




try:
    import servicemanager 
    import win32event  
    import win32service  
    import win32serviceutil 

    _HAS_PYWIN32 = True
except ImportError:
    _HAS_PYWIN32 = False


if _HAS_PYWIN32:

    class OGKAgentWindowsService(win32serviceutil.ServiceFramework):
        _svc_name_ = "OGKAgentService"
        _svc_display_name_ = "OpenPact (OGK) Parental Protection Agent"
        _svc_description_ = "Thực thi chính sách an toàn trực tuyến, lọc DNS và quản lý thời lượng minh bạch cho trẻ."

        def __init__(self, args: Any) -> None:
            super().__init__(args)
            self._hwait_stop = win32event.CreateEvent(None, 0, 0, None)
            self._runtime: AgentRuntime | None = None

        def SvcStop(self) -> None:  
            self.ReportServiceStatus(win32service.SERVICE_STOP_PENDING)
            if self._runtime:
                self._runtime.stop()
            win32event.SetEvent(self._hwait_stop)

        def SvcDoRun(self) -> None:  
            servicemanager.LogMsg(
                servicemanager.EVENTLOG_INFORMATION_TYPE,
                servicemanager.PYS_SERVICE_STARTED,
                (self._svc_name_, ""),
            )
            cfg = load_config()
            self._runtime = AgentRuntime(cfg, machine_dpapi=True)
            self._runtime.start()
            win32event.WaitForSingleObject(self._hwait_stop, win32event.INFINITE)



def _setup_logging(verbose: bool = False) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )


def main(argv: list[str] | None = None) -> int:
    args_list = list(sys.argv[1:] if argv is None else argv)

    if args_list and args_list[0] in ("install", "update", "remove", "start", "stop", "restart", "debug"):
        if not _HAS_PYWIN32:
            print("Lỗi: Cần cài đặt `pywin32` (`pip install pywin32`) để quản lý Windows Service.")
            return 1
        win32serviceutil.HandleCommandLine(OGKAgentWindowsService, argv=[sys.argv[0], *args_list])
        return 0

    parser = argparse.ArgumentParser(prog="ogk_agent", description="OGK Agent — OpenPact Windows Client")
    parser.add_argument("-v", "--verbose", action="store_true", help="Bật log chi tiết (DEBUG)")
    parser.add_argument("--data-dir", default=None, help="Thư mục lưu dữ liệu cục bộ của agent")

    sub = parser.add_subparsers(dest="cmd", required=True)

    p_enroll = sub.add_parser("enroll", help="Ghép đôi máy tính với tài khoản phụ huynh bằng mã 8 ký tự")
    p_enroll.add_argument("--server", required=True, help="URL OGK Server (VD: http://127.0.0.1:8000)")
    p_enroll.add_argument("--code", required=True, help="Mã ghép đôi 8 ký tự phụ huynh vừa tạo")
    p_enroll.add_argument("--name", default=None, help="Tên hiển thị cho thiết bị")
    p_enroll.add_argument("--machine-scope", action="store_true", help="Mã hóa DPAPI cấp máy (dùng cho Windows Service)")

    p_run = sub.add_parser("run", help="Chạy OGK Agent ở chế độ console (tiện debug/demo)")
    p_run.add_argument("--server", default=None, help="Ghi đè URL server")
    p_run.add_argument("--dns-port", type=int, default=None, help="Cổng DNS proxy cục bộ (mặc định 53)")
    p_run.add_argument("--ipc-port", type=int, default=None, help="Cổng Local IPC (mặc định 47831)")
    p_run.add_argument("--no-dns", action="store_true", help="Tắt DNS proxy cục bộ")
    p_run.add_argument("--system-dns", action="store_true", help="Tự trỏ DNS Windows sang 127.0.0.1 (cần quyền Admin)")
    p_run.add_argument("--lock-dns", action="store_true", help="Chống đổi DNS thủ công & chặn DNS ngoài port 53 (cần Admin)")
    p_run.add_argument("--lock-acl", action="store_true", help="Áp dụng ACL chỉ SYSTEM/Administrators được ghi thư mục Agent")
    p_run.add_argument("--enforce-lock", action="store_true", help="Gọi LockWorkStation() thật khi khóa máy")
    p_run.add_argument("--http-proxy-port", type=int, default=None, help="Bật HTTP/HTTPS proxy lọc theo đường dẫn tại cổng này")
    p_run.add_argument("--tray", action="store_true", help="Tự mở kèm giao diện System Tray / Minh bạch cho trẻ")
    p_run.add_argument("--require-tray", action="store_true", help="Tự tạm dừng giám sát nếu mất icon / mất tín hiệu Tray (F5)")
    p_run.add_argument("--tray-timeout", type=float, default=None, help="Ngưỡng mất tín hiệu Tray (giây) trước khi tự tạm dừng giám sát")

    p_harden = sub.add_parser("harden-dns", help="Xem/áp dụng chính sách trình duyệt tắt DoH (Chrome/Edge/Firefox)")
    p_harden.add_argument("--apply", action="store_true", help="Ghi khóa Group Policy Registry tắt DoH cho Chrome & Edge (cần Admin)")

    p_tray = sub.add_parser("tray", help="Mở biểu tượng khay hệ thống (System Tray) cho trẻ")
    p_tray.add_argument("--ipc-port", type=int, default=None, help="Cổng Local IPC kết nối với Agent")
    p_tray.add_argument("--strict-tray", action="store_true", help="Thoát mã lỗi nếu không hiển thị được icon khay")

    p_trans = sub.add_parser("transparency", help="Mở trực tiếp cửa sổ minh bạch cho trẻ")
    p_trans.add_argument("--ipc-port", type=int, default=None, help="Cổng Local IPC kết nối với Agent")

    sub.add_parser("protect-dir", help="Áp dụng ACL chỉ SYSTEM và Administrators cho thư mục dữ liệu Agent (cần Admin)")

    p_uninst = sub.add_parser("uninstall", help="Gỡ cài đặt hợp pháp (xác thực mật khẩu phụ huynh & ghi nhật ký F4)")
    p_uninst.add_argument("--server", default=None, help="Ghi đè URL server")
    p_uninst.add_argument("--email", default=None, help="Email tài khoản phụ huynh")
    p_uninst.add_argument("--password", default=None, help="Mật khẩu phụ huynh (khuyên bỏ trống để nhập ẩn)")
    p_uninst.add_argument("--machine-scope", action="store_true", help="Đọc credential DPAPI cấp máy (Windows Service)")

    p_dns = sub.add_parser("test-dns", help="Gửi truy vấn kiểm thử trực tiếp tới DNS Proxy cục bộ")
    p_dns.add_argument("domains", nargs="+", help="Danh sách tên miền cần kiểm thử (VD: facebook.com dns.google)")
    p_dns.add_argument("--host", default="127.0.0.1", help="IP DNS Proxy (mặc định 127.0.0.1)")
    p_dns.add_argument("--port", type=int, default=5353, help="Cổng DNS Proxy (mặc định 5353)")

    ns = parser.parse_args(args_list)
    _setup_logging(ns.verbose)

    if ns.cmd == "test-dns":
        import dns.message
        import dns.query
        import dns.rcode
        import dns.rdatatype

        for dom in ns.domains:
            q = dns.message.make_query(dom, dns.rdatatype.A)
            try:
                resp = dns.query.udp(q, ns.host, port=ns.port, timeout=3.0)
                code = dns.rcode.to_text(resp.rcode())
                if resp.rcode() == dns.rcode.NXDOMAIN:
                    print(f"[CHẶN - NXDOMAIN]  {dom}")
                else:
                    answers = [rr.to_text() for rr in resp.answer]
                    summary = " | ".join(answers) if answers else "(không có bản ghi A)"
                    print(f"[CHO PHÉP - {code}] {dom}  ->  {summary}")
            except Exception as exc:
                print(f"[LỖI KẾT NỐI]      {dom}  ->  {exc}")
        return 0

    if ns.cmd == "harden-dns":
        recs = BrowserDoHPolicyHelper.get_recommendations()
        print(json.dumps(recs, ensure_ascii=False, indent=2))
        if ns.apply:
            ok = BrowserDoHPolicyHelper.apply_windows_policies()
            print("Áp dụng chính sách Registry tắt DoH:", "THÀNH CÔNG" if ok else "THẤT BẠI (cần chạy quyền Administrator)")
            return 0 if ok else 1
        return 0

    cfg = load_config(data_dir=ns.data_dir, server_url=getattr(ns, "server", None))

    if ns.cmd == "enroll":
        import httpx

        store = CredentialStore(cfg.credentials_path, machine_scope=bool(ns.machine_scope))
        client = ServerClient(cfg, store)
        try:
            creds = client.enroll_claim(ns.code, device_name=ns.name, server_url=ns.server)
            if ns.machine_scope:
                restrict_directory_acl(cfg.data_dir)
            cache = SQLiteCache(cfg.db_path)
            try:
                stale = cache.prune_stale_events(creds.device_id, creds.child_id)
                cached_pol = cache.load_policy()
                if cached_pol is not None and cached_pol.child_id != creds.child_id:
                    cache.clear_policy()
                if client.last_enrolled_age_group:
                    cache.set_meta("age_group", client.last_enrolled_age_group)
                if stale:
                    print(f"Đã dọn {stale} sự kiện cũ từ lần ghép đôi trước.")
            finally:
                cache.close()
            print(f"Ghép đôi thành công! device_id={creds.device_id} | child_id={creds.child_id}")
            return 0
        except httpx.HTTPStatusError as exc:
            try:
                detail = exc.response.json().get("detail", exc.response.text)
            except Exception:
                detail = exc.response.text
            print(f"Ghép đôi thất bại (HTTP {exc.response.status_code}): {detail}")
            return 1
        except httpx.RequestError as exc:
            print(f"Không kết nối được tới server {ns.server}: {exc}")
            return 1
        finally:
            client.close()

    if ns.cmd == "protect-dir":
        ok = restrict_directory_acl(cfg.data_dir)
        print(f"{'Đã' if ok else 'Không thể'} áp dụng ACL chỉ SYSTEM/Administrators cho {cfg.data_dir}")
        return 0 if ok else 1

    if ns.cmd == "uninstall":
        import httpx

        store = CredentialStore(cfg.credentials_path, machine_scope=bool(ns.machine_scope))
        client = ServerClient(cfg, store)
        if not client.is_enrolled:
            print("Thiết bị này chưa ghép đôi; không cần xác thực từ server.")
            return 0
        email = (ns.email or input("Email phụ huynh: ")).strip()
        password = ns.password or getpass.getpass("Mật khẩu phụ huynh: ")
        try:
            client.uninstall_device(email, password)
        except httpx.HTTPStatusError as exc:
            try:
                detail = exc.response.json().get("detail", exc.response.text)
            except Exception:
                detail = exc.response.text
            print(f"Gỡ cài đặt bị từ chối (HTTP {exc.response.status_code}): {detail}")
            return 1
        except httpx.RequestError as exc:
            print(f"Không kết nối được tới server để xác thực mật khẩu phụ huynh: {exc}")
            return 1
        finally:
            client.close()

        store.clear()
        cache = SQLiteCache(cfg.db_path)
        try:
            cache.clear_policy()
            cache.purge_child_activity()
        finally:
            cache.close()
        print("Đã xác thực phụ huynh, thu hồi thiết bị và xóa dữ liệu Agent hợp lệ (F4).")
        return 0

    if ns.cmd == "run":
        if ns.dns_port is not None:
            cfg.dns_port = ns.dns_port
        if ns.ipc_port is not None:
            cfg.ipc_port = ns.ipc_port
        if ns.no_dns:
            cfg.enable_dns_proxy = False
        if ns.system_dns:
            cfg.configure_system_dns = True
        if ns.lock_dns:
            cfg.lock_system_dns = True
        if ns.lock_acl:
            cfg.enforce_restricted_acl = True
        if ns.enforce_lock:
            cfg.enforce_os_lock = True
        if ns.http_proxy_port is not None:
            cfg.enable_http_proxy = True
            cfg.http_proxy_port = ns.http_proxy_port
        if ns.require_tray:
            cfg.require_tray_watchdog = True
        if ns.tray_timeout is not None:
            cfg.tray_watchdog_timeout_sec = max(2.0, float(ns.tray_timeout))

        runtime = AgentRuntime(cfg)

        def _sig_handler(_signum: int, _frame: Any) -> None:
            runtime._stop_event.set()

        signal.signal(signal.SIGINT, _sig_handler)
        signal.signal(signal.SIGTERM, _sig_handler)

        runtime.start()
        tray_proc = None
        tray_exit_reported = False
        if ns.tray:
            import subprocess

            tray_cmd = [sys.executable, "-m", "ogk_agent.service", "tray", "--ipc-port", str(runtime.ipc.port)]
            if ns.require_tray:
                tray_cmd.append("--strict-tray")
            tray_proc = subprocess.Popen(tray_cmd)
        try:
            while not runtime._stop_event.is_set():
                if tray_proc is not None and not tray_exit_reported:
                    rc = tray_proc.poll()
                    if rc is not None:
                        tray_exit_reported = True
                        if (ns.require_tray or rc != 0) and not runtime.monitoring_suspended:
                            log.error(
                                "Mất biểu tượng khay hệ thống (exit=%s) -> tự tạm dừng giám sát & báo phụ huynh (chờ icon hiển thị lại).",
                                rc,
                            )
                            runtime.handle_tray_heartbeat(visible=False, error=f"tray_exit_{rc}")
                runtime._stop_event.wait(timeout=1.0)
        finally:
            if tray_proc is not None and tray_proc.poll() is None:
                tray_proc.terminate()
            runtime.stop()
        return 0

    if ns.cmd == "tray":
        from ogk_agent.tray_ui.tray import run_tray

        port = ns.ipc_port or cfg.ipc_port
        run_tray(ipc_url=f"http://{cfg.ipc_host}:{port}", strict_tray=bool(ns.strict_tray))
        return 0

    if ns.cmd == "transparency":
        from ogk_agent.tray_ui.transparency import open_transparency_window

        port = ns.ipc_port or cfg.ipc_port
        open_transparency_window(ipc_url=f"http://{cfg.ipc_host}:{port}")
        return 0

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
