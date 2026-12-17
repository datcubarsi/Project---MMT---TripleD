# khi sever gửi 1 policy xuống. Làm sao Agent biết Policy này thực sự do Server tạo ra và không bị chỉnh sửa trên đường truyền?
# Đó là nhiệm vụ của policy_signer.py.

import hashlib
import hmac
import json

from app.config import settings

from collections.abc import Mapping
from typing import Any


ALGORITHM = "HMAC-SHA256"


def derive_device_key(device_id: str | bytes) -> bytes:
    """
    Chuyển device_id thành bytes và kiểm tra độ dài.
    """

    if isinstance(device_id, str):
        device_id = device_id.encode("utf-8")

    if not isinstance(device_id, bytes):
        raise TypeError("device_id phải có kiểu str hoặc bytes.")

    if not device_id:
        raise ValueError("device_id không được rỗng.")

    secret = getattr(settings, "policy_signing_secret", "") or getattr(settings, "master_key", "")
    return hmac.new(secret.encode(), b"policy-signing-v1:" + device_id, hashlib.sha256).digest()

#đảm bảo Server và Agent có thể tạo ra cùng một chuỗi byte từ cùng một nội dung Policy.
def canonical(child_id: str, version: int, data: dict) -> bytes:
    """
    Chuẩn hóa Policy thành JSON bytes.
    """
    body = {"child_id": child_id, "version": version, "data": data}
    try:
        # chuyển object thành json
        canonical_json = json.dumps(
            body,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        )

    except (TypeError, ValueError) as exc:
        raise ValueError("Policy không thể chuẩn hóa.") from exc

    return canonical_json.encode("utf-8")

#sign_policy() nhận Policy và secret, sau đó tạo ra chữ ký HMAC-SHA256.
def sign_policy(device_id: str, child_id: str, version: int, data: dict) -> str:
    """
    Tạo chữ ký HMAC-SHA256 cho Policy.
    """

    secret_bytes = derive_device_key(device_id)
    policy_bytes = canonical(child_id, version, data)

    signature = hmac.new(
        secret_bytes,
        policy_bytes,
        hashlib.sha256,
    ).hexdigest()

    return signature


def verify_policy(device_id: str, child_id: str, version: int, data: dict, signature: str) -> bool:
    """
    Kiểm tra chữ ký của Policy.
    """

    if not isinstance(signature, str):
        return False

    try:
        expected_signature = sign_policy(
            device_id=device_id,
            child_id=child_id,
            version=version,
            data=data
        )
    except (TypeError, ValueError):
        return False

    return hmac.compare_digest(
        expected_signature,
        signature,
    )

