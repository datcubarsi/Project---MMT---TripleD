"""Tiện ích xác thực hai yếu tố TOTP (RFC 6238, 6 chữ số, chu kỳ 30 giây) chỉ dùng thư viện chuẩn Python."""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import struct
import time
from urllib.parse import quote


def generate_totp_secret(num_bytes: int = 20) -> str:
    """Sinh chuỗi khóa bí mật Base32 chuẩn cho ứng dụng Authenticator."""
    raw = secrets.token_bytes(num_bytes)
    return base64.b32encode(raw).decode("ascii").rstrip("=")


def build_otpauth_uri(secret: str, email: str, issuer: str = "OpenPact") -> str:
    """Tạo URI `otpauth://totp/...` để quét QR hoặc nhập thủ công vào Authenticator."""
    label = quote(f"{issuer}:{email}")
    iss = quote(issuer)
    return f"otpauth://totp/{label}?secret={secret}&issuer={iss}&algorithm=SHA1&digits=6&period=30"


def _totp_at(secret: str, counter: int, digits: int = 6) -> str:
    clean = secret.strip().upper().replace(" ", "")
    pad = "=" * ((8 - len(clean) % 8) % 8)
    key = base64.b32decode(clean + pad, casefold=True)
    msg = struct.pack(">Q", counter)
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code_int = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return str(code_int % (10 ** digits)).zfill(digits)


def verify_totp_code(secret: str | None, code: str | None, *, window: int = 1, now_ts: float | None = None) -> bool:
    """Kiểm tra mã TOTP 6 số (cho phép sai lệch đồng hồ +-window bước 30 giây)."""
    if not secret or not code:
        return False
    cleaned = "".join(ch for ch in code.strip() if ch.isdigit())
    if len(cleaned) != 6:
        return False
    ts = time.time() if now_ts is None else float(now_ts)
    step = int(ts // 30)
    try:
        for offset in range(-window, window + 1):
            expected = _totp_at(secret, step + offset)
            if hmac.compare_digest(expected, cleaned):
                return True
    except Exception:
        return False
    return False
