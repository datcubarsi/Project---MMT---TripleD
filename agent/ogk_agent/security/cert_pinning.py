"""Kiểm tra ghim chứng chỉ TLS (Certificate / SPKI Pinning) cho HTTPS và WebSocket (`wss://`).

Hỗ trợ cả 2 định dạng pin phổ biến (và cho phép truyền nhiều pin để xoay vòng chứng chỉ không gián đoạn):
- `sha256/<base64-spki>` hoặc `spki-sha256:<hex>` (SHA-256 của SubjectPublicKeyInfo)
- `cert-sha256:<hex>` hoặc `<64-ký-tự-hex>` (SHA-256 của toàn bộ chứng chỉ X.509 dạng DER)
"""
from __future__ import annotations

import base64
import hashlib
import ssl
from collections.abc import Iterable

from cryptography import x509
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat


class CertificatePinError(ssl.SSLError):
    """Ngoại lệ khi chứng chỉ TLS của server không khớp danh sách pin cấu hình."""


def extract_cert_pins(cert_der: bytes) -> dict[str, str]:
    """Trích xuất fingerprint SHA-256 của cert DER và SPKI DER."""
    cert_sha256_hex = hashlib.sha256(cert_der).hexdigest().lower()
    cert_sha256_b64 = base64.b64encode(hashlib.sha256(cert_der).digest()).decode("ascii")

    cert = x509.load_der_x509_certificate(cert_der)
    spki_der = cert.public_key().public_bytes(
        encoding=Encoding.DER,
        format=PublicFormat.SubjectPublicKeyInfo,
    )
    spki_digest = hashlib.sha256(spki_der).digest()
    spki_sha256_hex = spki_digest.hex().lower()
    spki_sha256_b64 = base64.b64encode(spki_digest).decode("ascii")

    return {
        "cert_hex": cert_sha256_hex,
        "cert_b64": cert_sha256_b64,
        "spki_hex": spki_sha256_hex,
        "spki_b64": spki_sha256_b64,
    }


def _normalize_pin(pin: str) -> tuple[str, str]:
    p = pin.strip()
    low = p.lower()
    if low.startswith("sha256/"):
        return ("b64", p[7:].strip())
    if low.startswith("spki-sha256:"):
        return ("spki_hex", low[12:].replace(":", "").strip())
    if low.startswith("cert-sha256:"):
        return ("cert_hex", low[12:].replace(":", "").strip())
    cleaned = low.replace(":", "")
    if len(cleaned) == 64:
        return ("hex", cleaned)
    return ("b64", p)


def verify_peer_cert_der(cert_der: bytes | None, allowed_pins: Iterable[str]) -> bool:
    """Xác minh chứng chỉ DER của server có khớp ít nhất một pin trong `allowed_pins` không."""
    pins = [p.strip() for p in allowed_pins if p and p.strip()]
    if not pins:
        return True  # Không cấu hình pin -> chỉ dùng xác thực TLS tiêu chuẩn
    if not cert_der:
        raise CertificatePinError("Không nhận được chứng chỉ TLS từ server để kiểm tra pin.")

    actual = extract_cert_pins(cert_der)
    for pin in pins:
        kind, val = _normalize_pin(pin)
        if kind == "b64" and val in (actual["spki_b64"], actual["cert_b64"]):
            return True
        if kind == "spki_hex" and val == actual["spki_hex"]:
            return True
        if kind == "cert_hex" and val == actual["cert_hex"]:
            return True
        if kind == "hex" and val in (actual["spki_hex"], actual["cert_hex"]):
            return True

    raise CertificatePinError(
        f"Chứng chỉ TLS không khớp pin! SPKI=sha256/{actual['spki_b64']}, CERT={actual['cert_hex']}"
    )


def build_ssl_context(verify_tls: bool = True) -> ssl.SSLContext:
    """Tạo SSLContext chuẩn (TLS >= 1.2) cho kết nối HTTPS và WSS."""
    if verify_tls:
        ctx = ssl.create_default_context()
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        return ctx
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    return ctx


def verify_socket_pin(ssl_obj: ssl.SSLSocket | ssl.SSLObject | None, allowed_pins: Iterable[str]) -> None:
    """Kiểm tra pin trực tiếp trên một kết nối SSL đang mở (dùng cho WebSocket hoặc HTTPS stream)."""
    pins = [p.strip() for p in allowed_pins if p and p.strip()]
    if not pins:
        return
    if ssl_obj is None:
        raise CertificatePinError("Kết nối không sử dụng TLS trong khi đang bật certificate pinning.")
    cert_der = ssl_obj.getpeercert(binary_form=True)
    verify_peer_cert_der(cert_der, pins)
