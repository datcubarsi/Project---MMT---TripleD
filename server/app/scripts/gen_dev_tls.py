"""Tạo chứng chỉ TLS tự ký phục vụ chạy HTTPS (TLS 1.2+) và in mã SPKI Pin cho OGK-Agent (F5)."""
from __future__ import annotations

import argparse
import base64
import hashlib
import ipaddress
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID


def generate_self_signed_tls(out_dir: Path, *, san_ips: tuple[str, ...] = ("127.0.0.1",)) -> dict[str, str]:
    """Sinh `cert.pem` và `key.pem` kèm SHA-256 SPKI pin Base64 để cấu hình `OGK_TLS_PINS` trên Agent."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    cert_path = out_dir / "cert.pem"
    key_path = out_dir / "key.pem"

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "OpenPact Local Server")])
    now = datetime.now(timezone.utc)

    alt_names: list[x509.GeneralName] = [x509.DNSName("localhost")]
    for ip_str in san_ips:
        try:
            alt_names.append(x509.IPAddress(ipaddress.ip_address(ip_str)))
        except ValueError:
            pass

    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=365))
        .add_extension(x509.SubjectAlternativeName(alt_names), critical=False)
        .sign(key, hashes.SHA256())
    )

    key_path.write_bytes(
        key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.TraditionalOpenSSL,
            encryption_algorithm=serialization.NoEncryption(),
        )
    )
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))

    spki_der = cert.public_key().public_bytes(
        serialization.Encoding.DER,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    spki_b64 = base64.b64encode(hashlib.sha256(spki_der).digest()).decode("ascii")

    return {
        "cert_path": str(cert_path),
        "key_path": str(key_path),
        "spki_pin": f"sha256/{spki_b64}",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Tạo chứng chỉ TLS tự ký và mã SPKI pin cho OpenPact.")
    parser.add_argument("ips", nargs="*", help="Danh sách IP bổ sung đưa vào SAN (tuỳ chọn).")
    parser.add_argument("--out", default=None, help="Thư mục lưu cert.pem và key.pem (mặc định: server/certs).")
    parser.add_argument("--hosts", default="", help="Danh sách IP cách nhau bởi dấu phẩy đưa vào SAN.")
    ns = parser.parse_args(argv)

    extra_ips: list[str] = list(ns.ips)
    if ns.hosts:
        extra_ips.extend(h.strip() for h in ns.hosts.split(",") if h.strip())
    san_ips = tuple(dict.fromkeys(("127.0.0.1", "::1", *extra_ips)))
    out_dir = Path(ns.out) if ns.out else Path(__file__).resolve().parents[2] / "certs"
    info = generate_self_signed_tls(out_dir, san_ips=san_ips)
    print("Đã tạo chứng chỉ TLS tự ký (TLS 1.2+):")
    print(f"  Cert     : {info['cert_path']}")
    print(f"  Key      : {info['key_path']}")
    print(f"  SPKI Pin : {info['spki_pin']}")
    print("\nLệnh chạy Server HTTPS:")
    print(f"  python -m uvicorn app.main:app --host 0.0.0.0 --port 8443 --ssl-keyfile {info['key_path']} --ssl-certfile {info['cert_path']}")
    print("\nBiến môi trường ghim chứng chỉ trên Agent:")
    print(f"  $env:OGK_TLS_PINS = \"{info['spki_pin']}\"")
    print(f"  $env:OGK_VERIFY_TLS = \"false\"  # dùng cho chứng chỉ tự ký khi đã ghim SPKI pin")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
