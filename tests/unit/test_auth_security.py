"""Unit tests cho tầng xác thực, mật khẩu, phiên, CSRF và mã hóa dữ liệu (F5, NT2)."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.models.audit import AuditLog
from app.models.child import Child
from app.models.command import ChildRequest
from app.models.device import Device
from app.models.user import User
from app.security.crypto import decrypt_text, encrypt_text
from app.security.passwords import hash_password, verify_password

pytestmark = pytest.mark.unit


def test_argon2id_password_policy_validation(client: TestClient):
    """Mật khẩu phải băm bằng Argon2id, >= 10 ký tự, không chứa tên email và không quá đơn giản (F5)."""
    # Quá ngắn (< 10 ký tự)
    r_short = client.post(
        "/auth/register",
        json={"email": "mom@openpact.app", "full_name": "Mẹ", "password": "Short1!"},
    )
    assert r_short.status_code == 422

    # Chứa phần tên email
    r_email = client.post(
        "/auth/register",
        json={"email": "minhanh@openpact.app", "full_name": "Minh Anh", "password": "MinhAnh@2026"},
    )
    assert r_email.status_code == 422

    # Hợp lệ
    r_ok = client.post(
        "/auth/register",
        json={"email": "mom@openpact.app", "full_name": "Mẹ An", "password": "VeryStrong#2026"},
    )
    assert r_ok.status_code == 201
    hashed = hash_password("VeryStrong#2026")
    assert hashed.startswith("$argon2")
    assert verify_password("VeryStrong#2026", hashed)
    assert not verify_password("WrongPass#2026", hashed)


def test_account_lockout_after_five_failed_logins(client: TestClient, db_session):
    """Sai mật khẩu 5 lần liên tiếp -> khóa tài khoản 15 phút và ghi AuditLog (F5)."""
    client.post(
        "/auth/register",
        json={"email": "locktest@openpact.app", "full_name": "Parent", "password": "CorrectPass#2026"},
    )

    for _ in range(5):
        resp = client.post("/auth/login", json={"email": "locktest@openpact.app", "password": "WrongPassword#1"})
        assert resp.status_code == 401

    # Lần thứ 6 dù đúng mật khẩu vẫn bị từ chối vì đang khóa 15 phút
    resp_locked = client.post("/auth/login", json={"email": "locktest@openpact.app", "password": "CorrectPass#2026"})
    assert resp_locked.status_code == 401

    user = db_session.query(User).filter(User.email == "locktest@openpact.app").one()
    assert user.locked_until is not None
    locked_audit = db_session.query(AuditLog).filter(AuditLog.action == "auth.account_locked").first()
    assert locked_audit is not None


def test_login_rate_limit_enforced(client: TestClient):
    """Vượt ngưỡng 10 request / 60 giây vào /auth/login bị chặn 429 Too Many Requests (F5)."""
    for i in range(10):
        r = client.post("/auth/login", json={"email": f"noone{i}@openpact.app", "password": "BadPassword#123"})
        assert r.status_code == 401

    r11 = client.post("/auth/login", json={"email": "noone11@openpact.app", "password": "BadPassword#123"})
    assert r11.status_code == 429
    assert "Retry-After" in r11.headers


def test_session_cookie_csrf_and_server_side_revocation(client: TestClient):
    """Cookie HttpOnly/SameSite=Lax, bắt buộc X-CSRF-Token khi ghi, và logout hủy phiên phía server (F5)."""
    reg = client.post(
        "/auth/register",
        json={"email": "cookie_owner@openpact.app", "full_name": "Session Parent", "password": "ValidStrong#2026"},
    )
    assert reg.status_code == 201, reg.text
    login = client.post("/auth/login", json={"email": "cookie_owner@openpact.app", "password": "ValidStrong#2026"})
    assert login.status_code == 200
    csrf_token = login.json()["csrf_token"]

    set_cookie = login.headers.get("set-cookie", "").lower()
    assert "httponly" in set_cookie
    assert "samesite=lax" in set_cookie
    stolen_cookie = client.cookies.get("ogk_session")
    assert stolen_cookie

    # Thao tác ghi thiếu CSRF -> 403
    no_csrf = client.post("/children", json={"display_name": "Bé Na"})
    assert no_csrf.status_code == 403

    # Có CSRF -> 201
    with_csrf = client.post("/children", json={"display_name": "Bé Na"}, headers={"X-CSRF-Token": csrf_token})
    assert with_csrf.status_code == 201

    # Logout hủy phiên ở DB -> cookie cũ dù giữ lại vẫn bị 401
    out = client.post("/auth/logout", headers={"X-CSRF-Token": csrf_token})
    assert out.status_code == 204

    client.cookies.set("ogk_session", stolen_cookie)
    assert client.get("/auth/me").status_code == 401


def test_aes_gcm_encryption_at_rest_for_sensitive_fields(db_session):
    """Tên biệt danh trẻ và lời nhắn yêu cầu phải mã hóa AES-GCM trong SQLite, không lưu plaintext (F5)."""
    cipher = encrypt_text("Tin nhắn bí mật của bé")
    assert cipher.startswith("v1:")
    assert "bí mật" not in cipher
    assert decrypt_text(cipher) == "Tin nhắn bí mật của bé"

    parent = User(email="enc@openpact.app", full_name="Parent", password_hash=hash_password("StrongPass#2026"))
    db_session.add(parent)
    db_session.flush()

    child = Child(parent_id=parent.id, display_name="Minh Khôi Bí Mật")
    db_session.add(child)
    db_session.flush()

    dev = Device(
        child_id=child.id,
        parent_id=parent.id,
        name="Laptop",
        fingerprint_hash="a" * 64,
        consent_by=parent.id,
    )
    db_session.add(dev)
    db_session.flush()

    req = ChildRequest(
        child_id=child.id,
        device_id=dev.id,
        type="more_time",
        minutes=15,
        message="Xin thêm giờ làm bài Toán",
    )
    db_session.add(req)
    db_session.commit()

    # Đọc thô trực tiếp từ SQLite (bỏ qua ORM TypeDecorator) -> phải là chuỗi mã hóa v1:...
    raw_name = db_session.execute(text("SELECT display_name FROM children WHERE id = :id"), {"id": child.id}).scalar_one()
    raw_msg = db_session.execute(text("SELECT message FROM child_requests WHERE id = :id"), {"id": req.id}).scalar_one()
    assert raw_name.startswith("v1:") and "Minh Khôi" not in raw_name
    assert raw_msg.startswith("v1:") and "Toán" not in raw_msg

    # Đọc qua ORM -> giải mã đúng
    db_session.expire_all()
    assert db_session.get(Child, child.id).display_name == "Minh Khôi Bí Mật"
    assert db_session.get(ChildRequest, req.id).message == "Xin thêm giờ làm bài Toán"


def test_totp_2fa_setup_enable_login_and_disable(client: TestClient):
    """TOTP 2FA (F5 Điểm cộng): tạo khóa, xác nhận 6 số để bật, chặn đăng nhập thiếu mã và tắt khi xác nhận đúng."""
    import time
    from app.security.totp import _totp_at

    assert client.post(
        "/auth/register",
        json={"email": "2fa_parent@openpact.app", "full_name": "Phụ huynh 2FA", "password": "VeryStrong#2026"},
    ).status_code == 201
    r_log = client.post("/auth/login", json={"email": "2fa_parent@openpact.app", "password": "VeryStrong#2026"})
    assert r_log.status_code == 200
    csrf = r_log.json()["csrf_token"]
    client.headers.update({"X-CSRF-Token": csrf})

    setup = client.post("/auth/2fa/setup")
    assert setup.status_code == 200
    secret = setup.json()["secret"]
    assert setup.json()["otpauth_uri"].startswith("otpauth://totp/")

    # Sai mã -> 400
    assert client.post("/auth/2fa/enable", json={"code": "000000"}).status_code == 400

    # Đúng mã -> bật thành công
    valid_code = _totp_at(secret, int(time.time() // 30))
    assert client.post("/auth/2fa/enable", json={"code": valid_code}).status_code == 200
    assert client.get("/auth/me").json()["totp_enabled"] is True

    # Đăng xuất -> đăng nhập lại thiếu totp_code bị từ chối 401
    assert client.post("/auth/logout").status_code == 204
    missing = client.post("/auth/login", json={"email": "2fa_parent@openpact.app", "password": "VeryStrong#2026"})
    assert missing.status_code == 401 and "TOTP" in missing.text

    # Có mã hợp lệ -> đăng nhập thành công
    valid_code2 = _totp_at(secret, int(time.time() // 30))
    ok = client.post(
        "/auth/login",
        json={"email": "2fa_parent@openpact.app", "password": "VeryStrong#2026", "totp_code": valid_code2},
    )
    assert ok.status_code == 200 and ok.json()["user"]["totp_enabled"] is True
    client.headers.update({"X-CSRF-Token": ok.json()["csrf_token"]})

    # Tắt 2FA đòi mật khẩu + mã TOTP
    assert client.post("/auth/2fa/disable", json={"password": "WrongPass#1", "code": valid_code2}).status_code == 400
    assert client.post("/auth/2fa/disable", json={"password": "VeryStrong#2026", "code": valid_code2}).status_code == 200
    assert client.get("/auth/me").json()["totp_enabled"] is False

    # Sau khi tắt 2FA có thể đăng nhập không cần mã
    assert client.post("/auth/logout").status_code == 204
    after = client.post("/auth/login", json={"email": "2fa_parent@openpact.app", "password": "VeryStrong#2026"})
    assert after.status_code == 200
