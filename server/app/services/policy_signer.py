# khi sever gửi 1 policy xuống. Làm sao Agent biết Policy này thực sự do Server tạo ra và không bị chỉnh sửa trên đường truyền?
# Đó là nhiệm vụ của policy_signer.py.

import hashlib
import hmac
import json

from collections.abc import Mapping
from typing import Any


ALGORITHM = "HMAC-SHA256"


def _get_secret(secret: str | bytes) -> bytes:
    """
    Chuyển secret thành bytes và kiểm tra độ dài.
    """

    if isinstance(secret, str):
        secret = secret.encode("utf-8")

    if not isinstance(secret, bytes):
        raise TypeError("Secret phải có kiểu str hoặc bytes.")

    if len(secret) < 32:
        raise ValueError("Secret phải có ít nhất 32 bytes.")

    return secret

#đảm bảo Server và Agent có thể tạo ra cùng một chuỗi byte từ cùng một nội dung Policy.
def _canonicalize_policy(policy: Mapping[str, Any]) -> bytes:
    """
    Chuẩn hóa Policy thành JSON bytes.
    """

    if not isinstance(policy, Mapping):
        raise TypeError("Policy phải là Mapping.")

    try:
        # chuyển object thành json
        canonical_json = json.dumps(
            policy,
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
    policy_bytes = _canonicalize_policy(policy)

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
