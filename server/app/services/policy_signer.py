# khi sever gửi 1 policy xuống. Làm sao Agent biết Policy này thực sự do Server tạo ra và không bị chỉnh sửa trên đường truyền?
# Đó là nhiệm vụ của policy_signer.py.

import hashlib
import hmac
import json

from app.config import settings

from collections.abc import Mapping
from typing import Any


ALGORITHM = "HMAC-SHA256"


def derive_devic_key(device_id: str | bytes) -> bytes:
    """
    Chuyển device_id thành bytes và kiểm tra độ dài.
    """

    if isinstance(device_id, str):
        device_id = device_id.encode("utf-8")

    if not isinstance(device_id, bytes):
        raise TypeError("device_id phải có kiểu str hoặc bytes.")

    if len(device_id) < 32:
        raise ValueError("device_id phải có ít nhất 32 bytes.")

    return device_id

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
def sign_policy(
    policy: Mapping[str, Any],
    secret: str | bytes,
) -> str:
    """
    Tạo chữ ký HMAC-SHA256 cho Policy.
    """

    secret_bytes = _get_secret(secret)
    policy_bytes = canonical(policy)

    signature = hmac.new(
        secret_bytes,
        policy_bytes,
        hashlib.sha256,
    ).hexdigest()

    return signature


def verify_policy(
    policy: Mapping[str, Any],
    signature: str,
    secret: str | bytes,
) -> bool:
    """
    Kiểm tra chữ ký của Policy.
    """

    if not isinstance(signature, str):
        return False

    try:
        expected_signature = sign_policy(
            policy=policy,
            secret=secret,
        )

    except (TypeError, ValueError):
        return False

    return hmac.compare_digest(
        expected_signature,
        signature,
    )

# đóng gói policy, đi kèm alogrithm and signature
def create_signed_policy(
    policy: Mapping[str, Any],
    secret: str | bytes,
) -> dict[str, Any]:
    """
    Tạo Policy kèm chữ ký.
    """

    return {
        "policy": dict(policy),
        "algorithm": ALGORITHM,
        "signature": sign_policy(
            policy=policy,
            secret=secret,
        ),
    }

# check lại gói policy ở hàm 6
def verify_signed_policy(
    signed_data: Mapping[str, Any],
    secret: str | bytes,
) -> bool:
    """
    Xác minh Policy đã được ký.
    """

    if not isinstance(signed_data, Mapping):
        return False

    policy = signed_data.get("policy")
    algorithm = signed_data.get("algorithm")
    signature = signed_data.get("signature")

    if algorithm != ALGORITHM:
        return False

    if not isinstance(policy, Mapping):
        return False

    return verify_policy(
        policy=policy,
        signature=signature,
        secret=secret,
    )
