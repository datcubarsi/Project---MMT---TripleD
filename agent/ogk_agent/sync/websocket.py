"""Kết nối WebSocket thời gian thực tới `WS /ws/device`.

Khớp hoàn toàn giao thức của `server/app/ws/devices.py`:
- Xác thực bằng HTTP Header `Authorization: Bearer <access_token>` (không đưa token vào query string).
- Hỗ trợ kiểm tra TLS Certificate Pinning cho kết nối `wss://`.
- Nhận thông điệp tức thì: `command`, `policy_changed`, `revoked`, `pong`.
- Phản hồi `{"type": "ack", "command_id": ...}` và gửi `{"type": "ping"}` định kỳ.
- Tự động kết nối lại theo exponential backoff khi mất mạng hoặc token hết hạn (close code 1008).
"""
from __future__ import annotations

import asyncio
import inspect
import json
import logging
import threading
from typing import Any, Callable

import websockets
from websockets.exceptions import ConnectionClosed

from ogk_agent.config import AgentConfig
from ogk_agent.security.cert_pinning import CertificatePinError, build_ssl_context, verify_socket_pin
from ogk_agent.storage.sqlite_cache import SQLiteCache
from ogk_agent.sync.client import DeviceRevokedError, ServerClient

log = logging.getLogger("ogk_agent.websocket")


class WebSocketWorker:
    """Worker nền duy trì kết nối WebSocket liên tục với OGK Server."""

    def __init__(
        self,
        config: AgentConfig,
        cache: SQLiteCache,
        client: ServerClient,
        *,
        on_command: Callable[[dict[str, Any]], None],
        on_policy_changed: Callable[[int | None], None],
        on_revoked: Callable[[], None],
        on_sync_requested: Callable[[], None] | None = None,
        on_task_updated: Callable[[dict[str, Any]], None] | None = None,
        on_purge_cache: Callable[[str | None], None] | None = None,
    ) -> None:
        self.config = config
        self.cache = cache
        self.client = client
        self._on_command = on_command
        self._on_policy_changed = on_policy_changed
        self._on_revoked = on_revoked
        self._on_sync_requested = on_sync_requested
        self._on_task_updated = on_task_updated
        self._on_purge_cache = on_purge_cache

        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self.connected: bool = False

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run_thread, name="ogk-websocket", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        loop = self._loop
        if loop and loop.is_running():
            loop.call_soon_threadsafe(self._cancel_tasks, loop)
        if self._thread:
            self._thread.join(timeout=5.0)

    @staticmethod
    def _cancel_tasks(loop: asyncio.AbstractEventLoop) -> None:
        for task in asyncio.all_tasks(loop):
            task.cancel()

    def _run_thread(self) -> None:
        loop = asyncio.new_event_loop()
        self._loop = loop
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(self._connect_loop())
        except asyncio.CancelledError:
            pass
        finally:
            loop.close()
            self._loop = None

    def _build_connect_kwargs(self, token: str) -> dict[str, Any]:
        headers = {"Authorization": f"Bearer {token}"}
        params = inspect.signature(websockets.connect).parameters
        kwargs: dict[str, Any] = {"ping_interval": None}  # Tự dùng {"type": "ping"} theo giao thức server
        if "additional_headers" in params:
            kwargs["additional_headers"] = headers
        else:
            kwargs["extra_headers"] = headers
        if self.config.ws_url.startswith("wss://"):
            kwargs["ssl"] = build_ssl_context(verify_tls=self.config.verify_tls)
        return kwargs

    async def _connect_loop(self) -> None:
        backoff = 1.0
        force_refresh = False

        while not self._stop.is_set():
            if not self.client.is_enrolled:
                await asyncio.sleep(2.0)
                continue

            try:
                token = await asyncio.to_thread(self.client.get_valid_access_token, force_refresh)
                force_refresh = False
            except DeviceRevokedError:
                self.connected = False
                self._on_revoked()
                return
            except Exception as exc:
                log.debug("Chưa lấy được token cho WebSocket: %s", exc)
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 60.0)
                continue

            ws_url = self.config.ws_url
            kwargs = self._build_connect_kwargs(token)
            try:
                async with websockets.connect(ws_url, **kwargs) as ws:
                    if ws_url.startswith("wss://") and self.config.tls_pins:
                        transport = getattr(ws, "transport", None)
                        ssl_obj = transport.get_extra_info("ssl_object") if transport else None
                        verify_socket_pin(ssl_obj, self.config.tls_pins)

                    self.connected = True
                    backoff = 1.0
                    self.cache.touch_online()
                    log.info("Đã kết nối WebSocket tới %s", ws_url)
                    await self._session_loop(ws)
            except CertificatePinError as exc:
                self.connected = False
                log.error("Lỗi Certificate Pinning trên WebSocket: %s", exc)
            except ConnectionClosed as exc:
                self.connected = False
                if exc.code == 1008:
                    # Server từ chối token -> làm mới token ở lần kết nối kế tiếp
                    force_refresh = True
                log.debug("WebSocket đóng (code=%s), sẽ kết nối lại sau %.1fs", exc.code, backoff)
            except asyncio.CancelledError:
                self.connected = False
                raise
            except Exception as exc:
                self.connected = False
                log.debug("Lỗi kết nối WebSocket (%s), thử lại sau %.1fs", exc, backoff)

            if not self._stop.is_set():
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 60.0)

    async def _session_loop(self, ws: Any) -> None:
        ping_task = asyncio.create_task(self._ping_loop(ws))
        # Đồng bộ ngay mỗi lần kết nối/kết nối lại WebSocket để bù các thay đổi policy trong lúc rớt mạng
        sync_task = asyncio.create_task(asyncio.to_thread(self._on_policy_changed, None))
        try:
            async for raw in ws:
                if self._stop.is_set():
                    break
                try:
                    msg = json.loads(raw)
                except ValueError:
                    continue
                if not isinstance(msg, dict):
                    continue
                await self._handle_message(ws, msg)
        finally:
            ping_task.cancel()
            if not sync_task.done():
                sync_task.cancel()
            for task in (ping_task, sync_task):
                try:
                    await task
                except asyncio.CancelledError:
                    pass
                except Exception:
                    pass

    async def _ping_loop(self, ws: Any) -> None:
        while not self._stop.is_set():
            await asyncio.sleep(self.config.ws_ping_interval_sec)
            await ws.send(json.dumps({"type": "ping"}))

    async def _handle_message(self, ws: Any, msg: dict[str, Any]) -> None:
        mtype = msg.get("type")
        if mtype == "pong":
            self.cache.touch_online()
            return

        if mtype == "sync_now":
            if self._on_sync_requested:
                self._on_sync_requested()
            return

        if mtype == "policy_changed":
            version = msg.get("version")
            log.info("Nhận thông báo policy_changed (version=%s) qua WebSocket", version)
            await asyncio.to_thread(self._on_policy_changed, version)
            return

        if mtype == "task_updated":
            log.info("Nhận thông báo task_updated (event=%s) qua WebSocket", msg.get("event"))
            if self._on_task_updated:
                await asyncio.to_thread(self._on_task_updated, msg)
            return

        if mtype == "purge_cache":
            log.info("Nhận lệnh purge_cache từ server qua WebSocket")
            if self._on_purge_cache:
                await asyncio.to_thread(self._on_purge_cache, msg.get("purged_at"))
            return

        if mtype == "revoked":
            log.warning("Nhận lệnh revoked từ server qua WebSocket!")
            await asyncio.to_thread(self._on_revoked)
            await ws.close(code=1000)
            return

        if mtype == "command":
            cmd_id = msg.get("id")
            if not isinstance(cmd_id, str):
                return
            if not self.cache.is_command_processed(cmd_id):
                try:
                    await asyncio.to_thread(self._on_command, msg)
                    self.cache.mark_command_processed(cmd_id, str(msg.get("command", "")))
                except Exception as exc:
                    log.exception("Lỗi thực thi lệnh %s qua WebSocket: %s", cmd_id, exc)
                    return
            await ws.send(json.dumps({"type": "ack", "command_id": cmd_id}))
