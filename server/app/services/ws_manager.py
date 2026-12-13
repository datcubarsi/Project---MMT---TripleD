"""Quản lý kết nối WebSocket của các agent để đẩy lệnh khẩn (mục tiêu < 5 giây).
Lưu trong RAM của tiến trình: chạy nhiều worker thì cần Redis pub/sub (nêu rõ giới hạn này trong báo cáo)."""
import anyio
from fastapi import WebSocket


class ConnectionManager:
    def __init__(self) -> None:
        self._conns: dict[str, WebSocket] = {}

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
