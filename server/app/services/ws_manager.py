"""Quản lý kết nối WebSocket của các agent để đẩy lệnh khẩn (mục tiêu < 5 giây).
Lưu trong RAM của tiến trình: chạy nhiều worker thì cần Redis pub/sub (nêu rõ giới hạn này trong báo cáo)."""
import threading
import time

import anyio
from fastapi import WebSocket


class ConnectionManager:
    def __init__(self) -> None:
        self._conns: dict[str, WebSocket] = {}
        self._hb_lock = threading.Lock()
        self._hb_waiters: dict[str, list[threading.Event]] = {}

    async def connect(self, device_id: str, ws: WebSocket) -> None:
        old = self._conns.get(device_id)
        self._conns[device_id] = ws
        if old is not None and old is not ws:
            try:
                await old.close(code=1000)
            except Exception:
                pass

    def disconnect(self, device_id: str, ws: WebSocket) -> None:
        if self._conns.get(device_id) is ws:
            del self._conns[device_id]

    def is_online(self, device_id: str) -> bool:
        return device_id in self._conns

    def prepare_heartbeat_wait(self, device_id: str) -> threading.Event:
        ev = threading.Event()
        with self._hb_lock:
            self._hb_waiters.setdefault(device_id, []).append(ev)
        return ev

    def cleanup_heartbeat_wait(self, device_id: str, ev: threading.Event) -> None:
        with self._hb_lock:
            waiters = self._hb_waiters.get(device_id)
            if waiters and ev in waiters:
                waiters.remove(ev)
                if not waiters:
                    del self._hb_waiters[device_id]

    def notify_heartbeat(self, device_id: str) -> None:
        with self._hb_lock:
            waiters = self._hb_waiters.pop(device_id, [])
        for ev in waiters:
            ev.set()

    async def push(self, device_id: str, message: dict) -> bool:
        ws = self._conns.get(device_id)
        if ws is None:
            return False
        try:
            await ws.send_json(message)
            return True
        except Exception:
            self.disconnect(device_id, ws)
            return False


manager = ConnectionManager()


def push_from_sync(device_id: str, message: dict) -> bool:
    """Gọi từ endpoint đồng bộ (chạy trong worker thread của AnyIO). Ngoài ngữ cảnh đó thì trả False."""
    try:
        return bool(anyio.from_thread.run(manager.push, device_id, message))
    except RuntimeError:
        return False


def request_heartbeat_sync(device_ids: list[str], timeout_sec: float = 1.0) -> int:
    """Đẩy thông điệp sync_now tới các agent đang online và chờ heartbeat mới nhất về server."""
    waiters: list[tuple[str, threading.Event]] = []
    for did in device_ids:
        if not manager.is_online(did):
            continue
        ev = manager.prepare_heartbeat_wait(did)
        if push_from_sync(did, {"type": "sync_now"}):
            waiters.append((did, ev))
        else:
            manager.cleanup_heartbeat_wait(did, ev)

    if not waiters:
        return 0

    deadline = time.monotonic() + max(0.1, timeout_sec)
    synced = 0
    for did, ev in waiters:
        remaining = deadline - time.monotonic()
        if remaining > 0 and ev.wait(timeout=remaining):
            synced += 1
        manager.cleanup_heartbeat_wait(did, ev)
    return synced
