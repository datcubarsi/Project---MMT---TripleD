"""HTTP Client dùng chung cho OGK Agent: ghép đôi (enroll), tự động xoay vòng refresh token và certificate pinning."""
from __future__ import annotations

import hashlib
import logging
import platform
import socket
import threading
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

from ogk_agent.config import AgentConfig
from ogk_agent.security.cert_pinning import CertificatePinError, build_ssl_context, verify_socket_pin
from ogk_agent.security.dpapi import CredentialStore, DeviceCredentials

log = logging.getLogger("ogk_agent.client")


class DeviceRevokedError(RuntimeError):
    """Phát sinh khi thiết bị đã bị phụ huynh gỡ (revoked) và token không còn hiệu lực."""


def get_device_fingerprint() -> str:
    """Tạo fingerprint ổn định cho máy Windows để gửi tới `POST /enroll/claim`."""
    parts = [
        platform.node(),
        platform.system(),
        platform.machine(),
        str(uuid.getnode()),
    ]
    # Đọc MachineGuid từ Windows Registry nếu chạy trên Windows để bền vững hơn MAC address
    try:
        import winreg  # type: ignore[import-not-found]

        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography") as key:
            guid, _ = winreg.QueryValueEx(key, "MachineGuid")
            if guid:
                parts.append(str(guid))
    except Exception:
        pass
    raw = "|".join(parts).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


class _PinnedHTTPTransport(httpx.HTTPTransport):
    """HTTPTransport kiểm tra TLS Certificate/SPKI Pinning trước khi tin phản hồi HTTPS."""

    def __init__(self, pins: tuple[str, ...], **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._pins = pins

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        response = super().handle_request(request)
        if self._pins and request.url.scheme == "https":
            stream = response.extensions.get("network_stream")
            ssl_obj = stream.get_extra_info("ssl_object") if stream is not None else None
            try:
                verify_socket_pin(ssl_obj, self._pins)
            except CertificatePinError:
                response.close()
                raise
        return response


class ServerClient:
    """Client giao tiếp HTTPS/HTTP an toàn giữa OGK Agent và OGK Server."""

    def __init__(
        self,
        config: AgentConfig,
        cred_store: CredentialStore,
        *,
        transport: httpx.BaseTransport | None = None,
        timeout: float = 15.0,
    ) -> None:
        self.config = config
        self.cred_store = cred_store
        self._lock = threading.RLock()
        self._creds: DeviceCredentials | None = self.cred_store.load()
        self.last_enrolled_age_group: str | None = None

        if transport is None:
            ssl_ctx = build_ssl_context(verify_tls=config.verify_tls)
            transport = _PinnedHTTPTransport(pins=config.tls_pins, verify=ssl_ctx)

        base_url = (self._creds.server_url if self._creds else config.server_url).rstrip("/")
        self._http = httpx.Client(base_url=base_url, transport=transport, timeout=timeout)

    @property
    def credentials(self) -> DeviceCredentials | None:
        with self._lock:
            return self._creds

    @property
    def is_enrolled(self) -> bool:
        return self.credentials is not None

    def close(self) -> None:
        self._http.close()

    def _parse_iso(self, value: str) -> datetime:
        return datetime.fromisoformat(value.rstrip("Z")).replace(tzinfo=timezone.utc)

    def _access_expiring_soon(self, creds: DeviceCredentials, margin_sec: int = 60) -> bool:
        try:
            exp = self._parse_iso(creds.access_expires_at)
            return datetime.now(timezone.utc) + timedelta(seconds=margin_sec) >= exp
        except ValueError:
            return False

    # ---------- Enrollment & Token Rotation ----------

    def enroll_claim(self, code: str, device_name: str | None = None, server_url: str | None = None) -> DeviceCredentials:
        """Đổi mã ghép đôi 8 ký tự tại `POST /enroll/claim` để lấy device_id, token và device_key."""
        if server_url:
            clean_url = server_url.rstrip("/")
            self.config.server_url = clean_url
            self._http.base_url = httpx.URL(clean_url)

        name = (device_name or socket.gethostname() or "Windows-PC").strip()[:80]
        payload = {
            "code": code.strip().upper(),
            "fingerprint": get_device_fingerprint(),
            "device_name": name,
        }
        resp = self._http.post("/enroll/claim", json=payload)
        resp.raise_for_status()
        data = resp.json()

        creds = DeviceCredentials(
            server_url=str(self._http.base_url).rstrip("/"),
            device_id=data["device_id"],
            child_id=data["child_id"],
            device_name=name,
            device_key=data["device_key"],
            access_token=data["access_token"],
            access_expires_at=data["access_expires_at"],
            refresh_token=data["refresh_token"],
            refresh_expires_at=data["refresh_expires_at"],
        )
        with self._lock:
            self._creds = creds
            self.cred_store.save(creds)
            self.last_enrolled_age_group = data.get("age_group")
        self.config.save_overrides()
        log.info("Ghép đôi thành công thiết bị %s (child=%s)", creds.device_id, creds.child_id)
        return creds

    def refresh_tokens(self) -> DeviceCredentials:
        """Xoay vòng cặp access/refresh token qua `POST /enroll/refresh` (độc quyền bằng lock)."""
        with self._lock:
            if self._creds is None:
                raise DeviceRevokedError("Chưa ghép đôi thiết bị.")
            old_refresh = self._creds.refresh_token
            resp = self._http.post("/enroll/refresh", json={"refresh_token": old_refresh})
            if resp.status_code == 401:
                raise DeviceRevokedError("Refresh token không hợp lệ hoặc thiết bị đã bị gỡ.")
            resp.raise_for_status()
            tokens = resp.json()

            updated = DeviceCredentials(
                server_url=self._creds.server_url,
                device_id=self._creds.device_id,
                child_id=self._creds.child_id,
                device_name=self._creds.device_name,
                device_key=self._creds.device_key,
                access_token=tokens["access_token"],
                access_expires_at=tokens["access_expires_at"],
                refresh_token=tokens["refresh_token"],
                refresh_expires_at=tokens["refresh_expires_at"],
            )
            self._creds = updated
            self.cred_store.save(updated)
            log.debug("Đã làm mới access_token thành công cho device=%s", updated.device_id)
            return updated

    def get_valid_access_token(self, force_refresh: bool = False) -> str:
        """Trả về access_token còn hạn (tự động refresh nếu sắp hết hạn hoặc bị yêu cầu)."""
        with self._lock:
            if self._creds is None:
                raise DeviceRevokedError("Thiết bị chưa được ghép đôi.")
            if force_refresh or self._access_expiring_soon(self._creds):
                self.refresh_tokens()
            return self._creds.access_token

    def _authed_request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        token = self.get_valid_access_token()
        headers = dict(kwargs.pop("headers", {}) or {})
        headers["Authorization"] = f"Bearer {token}"

        resp = self._http.request(method, path, headers=headers, **kwargs)
        if resp.status_code == 401:
            # Thử làm mới token đúng một lần (tránh lặp vô hạn)
            new_token = self.get_valid_access_token(force_refresh=True)
            headers["Authorization"] = f"Bearer {new_token}"
            resp = self._http.request(method, path, headers=headers, **kwargs)
            if resp.status_code == 401:
                raise DeviceRevokedError("Token bị từ chối sau khi refresh; thiết bị có thể đã bị gỡ.")
        return resp

    # ---------- Device APIs ----------

    def fetch_policy(self, current_version: int | None = None) -> dict[str, Any]:
        params = {"version": current_version} if current_version is not None else None
        resp = self._authed_request("GET", "/policy/device", params=params)
        resp.raise_for_status()
        return resp.json()

    def send_heartbeat(
        self,
        *,
        policy_version: int,
        used_today_sec: int,
        locked: bool,
        agent_version: str,
        agent_time: str,
        tray_visible: bool | None = None,
        monitoring_active: bool | None = None,
        tray_reason: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "policy_version": max(0, int(policy_version)),
            "used_today_sec": max(0, min(86400, int(used_today_sec))),
            "locked": bool(locked),
            "agent_version": agent_version[:20],
            "agent_time": agent_time,
        }
        if tray_visible is not None:
            payload["tray_visible"] = bool(tray_visible)
        if monitoring_active is not None:
            payload["monitoring_active"] = bool(monitoring_active)
        if tray_reason is not None:
            payload["tray_reason"] = str(tray_reason)[:64]
        resp = self._authed_request("POST", "/heartbeat", json=payload)
        resp.raise_for_status()
        return resp.json()

    def report_tray_status(
        self,
        *,
        tray_visible: bool,
        monitoring_active: bool,
        reason: str | None = None,
    ) -> dict[str, Any]:
        """Báo cáo trạng thái biểu tượng Tray & tạm dừng/khôi phục giám sát lên Backend API (F5)."""
        resp = self._authed_request(
            "POST",
            "/devices/tray-status",
            json={
                "tray_visible": bool(tray_visible),
                "monitoring_active": bool(monitoring_active),
                "reason": reason[:64] if reason else None,
            },
        )
        resp.raise_for_status()
        return resp.json()

    def ack_command(self, command_id: str) -> None:
        resp = self._authed_request("POST", f"/commands/{command_id}/ack")
        if resp.status_code not in (200, 204, 404):
            resp.raise_for_status()

    def send_events_batch(self, events: list[dict[str, Any]]) -> dict[str, Any]:
        resp = self._authed_request("POST", "/events/batch", json={"events": events})
        resp.raise_for_status()
        return resp.json()

    def create_child_request(
        self,
        req_type: str,
        *,
        subject: str | None = None,
        minutes: int | None = None,
        message: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"type": req_type}
        if subject is not None:
            payload["subject"] = subject
        if minutes is not None:
            payload["minutes"] = int(minutes)
        if message is not None:
            payload["message"] = message[:200]
        resp = self._authed_request("POST", "/requests", json=payload)
        resp.raise_for_status()
        return resp.json()

    def get_my_requests(self) -> list[dict[str, Any]]:
        resp = self._authed_request("GET", "/requests/mine")
        resp.raise_for_status()
        return resp.json()

    def get_my_tasks(self) -> list[dict[str, Any]]:
        resp = self._authed_request("GET", "/tasks/mine")
        resp.raise_for_status()
        return resp.json()

    def complete_task(self, task_id: str, *, child_note: str | None = None) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "child_note": child_note.strip()[:200] if child_note and child_note.strip() else None
        }
        resp = self._authed_request("POST", f"/tasks/mine/{task_id}/complete", json=payload)
        resp.raise_for_status()
        return resp.json()

    def uninstall_device(self, parent_email: str, parent_password: str) -> dict[str, Any]:
        """Xác thực mật khẩu phụ huynh lên Server để gỡ cài đặt hợp lệ (F4)."""
        resp = self._authed_request(
            "POST",
            "/enroll/uninstall",
            json={"parent_email": parent_email.strip(), "parent_password": parent_password},
        )
        resp.raise_for_status()
        return resp.json()
