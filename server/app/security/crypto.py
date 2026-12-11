"""Mã hóa trường nhạy cảm bằng AES-GCM. Khóa dẫn xuất từ OGK_MASTER_KEY, không hardcode trong DB."""
import base64
import hashlib
import hmac
import os

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import Text
from sqlalchemy.types import TypeDecorator

from app.config import settingss

_PREFIX = "v1:"
_aes = AESGCM(hmac.new(settings.master_key.encode(), b"field-encryption-v1", hashlib.sha256).digest())


def encrypt_text(plain: str) -> str:
    nonce = os.urandom(12)
    ct = _aes.encrypt(nonce, plain.encode("utf-8"), None)
    return _PREFIX + base64.urlsafe_b64encode(nonce + ct).decode()


def decrypt_text(token: str) -> str:
    if not token.startswith(_PREFIX):
        return token
    raw = base64.urlsafe_b64decode(token[len(_PREFIX):])
    return _aes.decrypt(raw[:12], raw[12:], None).decode("utf-8")


class EncryptedString(TypeDecorator):
    """Cột tự mã hóa khi ghi, tự giải mã khi đọc. Không dùng để lọc/nhóm theo giá trị (mỗi lần mã hóa ra chuỗi khác nhau)."""

    impl = Text
    cache_ok = True

    def process_bind_param(self, value, dialect):
        return None if value is None else encrypt_text(value)

    def process_result_value(self, value, dialect):
        return None if value is None else decrypt_text(value)
