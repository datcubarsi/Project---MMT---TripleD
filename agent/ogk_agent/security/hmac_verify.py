"""Xác thực chữ ký HMAC-SHA256 cho policy nhận từ server (`GET /policy/device`).

Thuật toán chuẩn hóa và ký khớp hoàn toàn với `server/app/services/policy_signer.py`:
- JSON chuẩn hóa: `{"child_id": ..., "version": ..., "data": ...}` với
  `sort_keys=True`, `separators=(",", ":")`, `ensure_ascii=False`, `allow_nan=False`.
- Chữ ký: `HMAC-SHA256(bytes.fromhex(device_key), canonical_bytes).hexdigest()`.
- Đối chiếu an toàn thời gian hằng bằng `hmac.compare_digest`.
"""
from __future__ import annotations

import hashlib
import hmac
import json
from typing import Any


def canonical_policy_bytes(child_id: str, version: int, data: dict[str, Any]) -> bytes:
    """Chuẩn hóa nội dung policy thành chuỗi JSON bytes duy nhất."""
    body = {"child_id": child_id, "version": int(version), "data": data}
    try:
        canonical_json = json.dumps(
            body,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        )
    except (TypeError, ValueError) as exc:
        raise ValueError("Policy không thể chuẩn hóa sang JSON.") from exc
    return canonical_json.encode("utf-8")


def _decode_key(device_key: str | bytes) -> bytes:
    if isinstance(device_key, bytes):
        if not device_key:
            raise ValueError("device_key không được rỗng.")
        return device_key
    if isinstance(device_key, str):
        cleaned = device_key.strip()
        if not cleaned:
            raise ValueError("device_key không được rỗng.")
        try:
            return bytes.fromhex(cleaned)
        except ValueError as exc:
            raise ValueError("device_key dạng chuỗi phải là hex hợp lệ.") from exc
    raise TypeError("device_key phải có kiểu str (hex) hoặc bytes.")


def compute_policy_hmac(device_key: str | bytes, child_id: str, version: int, data: dict[str, Any]) -> str:
    """Tính chữ ký HMAC-SHA256 (chuỗi hex viết thường) cho policy."""
    key_bytes = _decode_key(device_key)
    payload_bytes = canonical_policy_bytes(child_id, version, data)
    return hmac.new(key_bytes, payload_bytes, hashlib.sha256).hexdigest()


def verify_policy_signature(
    device_key: str | bytes,
    child_id: str,
    version: int,
    data: dict[str, Any],
    signature: str,
) -> bool:
    """Trả True nếu chữ ký HMAC hợp lệ, ngược lại trả False (từ chối áp dụng policy)."""
    if not isinstance(signature, str) or not signature:
        return False
    try:
        expected = compute_policy_hmac(device_key, child_id, version, data)
    except (TypeError, ValueError):
        return False
    return hmac.compare_digest(expected, signature.strip().lower())
