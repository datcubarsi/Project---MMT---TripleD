"""Unit tests cho bảo mật phía Agent: TLS Certificate Pinning và Windows DPAPI (F5)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from ogk_agent.security.cert_pinning import (
    CertificatePinError,
    build_ssl_context,
    extract_cert_pins,
    verify_peer_cert_der,
)
from ogk_agent.security.dpapi import CredentialStore, DeviceCredentials

pytestmark = pytest.mark.unit


def _make_self_signed_cert_der() -> bytes:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "openpact.local")])
    now = datetime.now(timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1))
        .not_valid_after(now + timedelta(days=30))
        .sign(key, hashes.SHA256())
    )
    return cert.public_bytes(serialization.Encoding.DER)


def test_certificate_pinning_accepts_valid_pin_and_rejects_mismatch():
    """Agent ghim chứng chỉ SPKI/Cert và từ chối kết nối khi chứng chỉ không khớp (F5)."""
    cert_der = _make_self_signed_cert_der()
    pins = extract_cert_pins(cert_der)

    assert verify_peer_cert_der(cert_der, [f"sha256/{pins['spki_b64']}"]) is True
    assert verify_peer_cert_der(cert_der, [f"cert-sha256:{pins['cert_hex']}"]) is True

    with pytest.raises(CertificatePinError):
        verify_peer_cert_der(cert_der, ["sha256/AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA="])

    ctx = build_ssl_context(verify_tls=True)
    assert int(ctx.minimum_version) >= int(build_ssl_context(verify_tls=False).minimum_version)


def test_dpapi_credential_store_roundtrip_and_encrypted_on_disk(tmp_path: Path):
    """Bí mật thiết bị (device_key, tokens) lưu qua DPAPI không ở dạng JSON thuần trên đĩa (F5)."""
    cred_path = tmp_path / "credentials.dpapi"
    store = CredentialStore(cred_path, machine_scope=False)
    creds = DeviceCredentials(
        server_url="https://127.0.0.1:8443",
        device_id="dev-abc",
        child_id="child-xyz",
        device_name="Win11-Child",
        device_key="ab" * 32,
        access_token="access-secret-123",
        access_expires_at="2026-12-31T00:00:00Z",
        refresh_token="refresh-secret-456",
        refresh_expires_at="2027-01-31T00:00:00Z",
    )
    store.save(creds)

    raw_bytes = cred_path.read_bytes()
    assert b"access-secret-123" not in raw_bytes
    assert b"refresh-secret-456" not in raw_bytes

    loaded = store.load()
    assert loaded == creds
    store.clear()
    assert store.load() is None


def test_restrict_directory_acl_and_gen_dev_tls_pin(tmp_path: Path, monkeypatch):
    """ACL SID chuẩn (F5) gọi icacls đúng tham số và script gen_dev_tls tạo chứng chỉ khớp SPKI pin."""
    from types import SimpleNamespace
    from cryptography import x509 as cx509
    import ogk_agent.security.acl as acl_mod
    from app.scripts.gen_dev_tls import generate_self_signed_tls

    calls: list[list[str]] = []

    def fake_run(cmd, **_kwargs):
        calls.append(list(cmd))
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(acl_mod.subprocess, "run", fake_run)
    target = tmp_path / "agent_data"
    ok = acl_mod.restrict_directory_acl(target)
    if acl_mod.os.name == "nt":
        assert ok is True
        assert calls and calls[0][0] == "icacls"
        assert "*S-1-5-18:(OI)(CI)F" in calls[0] and "*S-1-5-32-544:(OI)(CI)F" in calls[0]
    else:
        assert ok is False

    info = generate_self_signed_tls(tmp_path / "certs", san_ips=("127.0.0.1", "10.0.0.5"))
    cert_pem = Path(info["cert_path"]).read_bytes()
    assert Path(info["key_path"]).exists()
    cert_der = cx509.load_pem_x509_certificate(cert_pem).public_bytes(serialization.Encoding.DER)
    assert verify_peer_cert_der(cert_der, [info["spki_pin"]]) is True
