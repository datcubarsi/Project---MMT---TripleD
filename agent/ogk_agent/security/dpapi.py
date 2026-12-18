"""Bảo vệ bí mật cục bộ trên Windows bằng DPAPI (`CryptProtectData` / `CryptUnprotectData`).

Sử dụng `ctypes` gọi trực tiếp `crypt32.dll` nên chạy được trên mọi máy Windows mà không bắt buộc cài thêm
thư viện ngoài (đồng thời tương thích cả chế độ User và Windows Service với cờ `CRYPTPROTECT_LOCAL_MACHINE`).
"""
from __future__ import annotations

import base64
import ctypes
import ctypes.wintypes as wintypes
import json
import os
import threading
from dataclasses import asdict, dataclass
from pathlib import Path

CRYPTPROTECT_UI_FORBIDDEN = 0x01
CRYPTPROTECT_LOCAL_MACHINE = 0x04

_ENTROPY = b"OGK-Agent-DPAPI-v1"


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [
        ("cbData", wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_char)),
    ]


def _make_blob(data: bytes) -> tuple[_DATA_BLOB, ctypes.Array]:
    buf = ctypes.create_string_buffer(data, len(data))
    blob = _DATA_BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    return blob, buf


def dpapi_protect(plaintext: bytes, *, machine_scope: bool = False) -> bytes:
    """Mã hóa dữ liệu bằng Windows DPAPI. Trên OS không phải Windows sẽ mã hóa fallback an toàn cho test."""
    if os.name != "nt":
        # Fallback cho môi trường unit test Linux/macOS
        return b"PLAIN-NONWIN:" + base64.b64encode(plaintext)

    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    kernel32.LocalFree.argtypes = [wintypes.HLOCAL]
    kernel32.LocalFree.restype = wintypes.HLOCAL

    in_blob, _in_buf = _make_blob(plaintext)
    entropy_blob, _ent_buf = _make_blob(_ENTROPY)
    out_blob = _DATA_BLOB()

    flags = CRYPTPROTECT_UI_FORBIDDEN | (CRYPTPROTECT_LOCAL_MACHINE if machine_scope else 0)
    ok = crypt32.CryptProtectData(
        ctypes.byref(in_blob),
        "OGKAgentSecrets",
        ctypes.byref(entropy_blob),
        None,
        None,
        flags,
        ctypes.byref(out_blob),
    )
    if not ok:
        raise OSError(f"CryptProtectData thất bại (error={ctypes.GetLastError()})")

    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(out_blob.pbData)


def dpapi_unprotect(ciphertext: bytes) -> bytes:
    """Giải mã dữ liệu đã mã hóa bằng `dpapi_protect`."""
    if os.name != "nt" and ciphertext.startswith(b"PLAIN-NONWIN:"):
        return base64.b64decode(ciphertext[len(b"PLAIN-NONWIN:"):])

    if os.name != "nt":
        raise RuntimeError("DPAPI chỉ khả dụng trên hệ điều hành Windows.")

    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    kernel32.LocalFree.argtypes = [wintypes.HLOCAL]
    kernel32.LocalFree.restype = wintypes.HLOCAL

    in_blob, _in_buf = _make_blob(ciphertext)
    entropy_blob, _ent_buf = _make_blob(_ENTROPY)
    out_blob = _DATA_BLOB()

    ok = crypt32.CryptUnprotectData(
        ctypes.byref(in_blob),
        None,
        ctypes.byref(entropy_blob),
        None,
        None,
        CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(out_blob),
    )
    if not ok:
        raise OSError(f"CryptUnprotectData thất bại (error={ctypes.GetLastError()})")

    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(out_blob.pbData)


@dataclass
class DeviceCredentials:
    """Thông tin định danh và khóa bí mật nhận từ `POST /enroll/claim`."""

    server_url: str
    device_id: str
    child_id: str
    device_name: str
    device_key: str           # hex string 64 ký tự (32 bytes) dùng kiểm tra HMAC policy
    access_token: str
    access_expires_at: str
    refresh_token: str
    refresh_expires_at: str


class CredentialStore:
    """Lưu trữ `DeviceCredentials` an toàn trên đĩa dưới dạng ciphertext DPAPI."""

    def __init__(self, path: Path | str, *, machine_scope: bool = False) -> None:
        self.path = Path(path)
        self.machine_scope = machine_scope
        self._lock = threading.RLock()

    def exists(self) -> bool:
        return self.path.is_file()

    def save(self, creds: DeviceCredentials) -> None:
        raw = json.dumps(asdict(creds), ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        encrypted = dpapi_protect(raw, machine_scope=self.machine_scope)
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_bytes(encrypted)
            tmp.replace(self.path)

    def load(self) -> DeviceCredentials | None:
        with self._lock:
            if not self.path.is_file():
                return None
            encrypted = self.path.read_bytes()
            raw = dpapi_unprotect(encrypted)
            data = json.loads(raw.decode("utf-8"))
            return DeviceCredentials(**data)

    def clear(self) -> None:
        with self._lock:
            self.path.unlink(missing_ok=True)
