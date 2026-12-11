
from typing import Any
from collections.abc import Mapping

from app.services.policy_signer import (
    create_signed_policy,
    verify_signed_policy,
)


def get_or_create_policy(
    policy: Mapping[str, Any],
    secret: str | bytes
) -> dict[str, Any]:
    """
    Tạo Policy kèm chữ ký để gửi xuống Agent.
    """

    return create_signed_policy(policy, secret)


def apply_policy(
    signed_data: Mapping[str, Any],
    secret: str | bytes
) -> dict[str, Any]:
    """
    Xác minh chữ ký và lấy nội dung Policy hợp lệ.
    """

    if not verify_signed_policy(signed_data, secret):
        raise ValueError("Policy không hợp lệ hoặc chữ ký không chính xác.")

    return dict(signed_data["policy"])
