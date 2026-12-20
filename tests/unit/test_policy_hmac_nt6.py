"""Unit tests cho lược đồ chính sách, ký/xác thực HMAC-SHA256 và danh sách miễn chặn NT6."""
from __future__ import annotations

import copy

import pytest
from fastapi.testclient import TestClient

from app.services.policy_service import PolicyData, always_allowed_domains, effective_data
from app.services.policy_signer import derive_device_key, sign_policy, verify_policy
from ogk_agent.dns_proxy.blocklist import BlocklistManager
from ogk_agent.enforcer.policy import PolicyEnforcer
from ogk_agent.security.hmac_verify import verify_policy_signature
from ogk_agent.storage.sqlite_cache import SQLiteCache

pytestmark = pytest.mark.unit


def test_policy_schema_validates_7x48_schedule_and_app_sha256():
    """Ma trận 7x48 và SHA-256 ứng dụng phải kiểm tra chặt định dạng đầu vào."""
    valid = PolicyData()
    assert len(valid.schedule) == 7
    assert all(len(row) == 48 for row in valid.schedule)

    with pytest.raises(ValueError):
        PolicyData(schedule=["1" * 47] * 7)  # sai độ dài khe 30 phút

    with pytest.raises(ValueError):
        PolicyData(apps=[{"name": "game.exe", "sha256": "not-a-sha256"}])

    ok_app = PolicyData(apps=[{"name": "notepad.exe", "sha256": "A" * 64}])
    assert ok_app.apps[0].sha256 == "a" * 64


def test_server_and_agent_hmac_policy_signature_and_tamper_rejection(tmp_path):
    """Chữ ký HMAC phía server khớp hoàn toàn với agent; sửa 1 bit dữ liệu -> agent từ chối (F4)."""
    device_id = "dev1234567890"
    child_id = "child987654321"
    device_key_hex = derive_device_key(device_id).hex()
    data = PolicyData(quota_weekday_min=90, blocked_domains=["tiktok.com"]).model_dump()

    sig = sign_policy(device_id, child_id, 3, data)
    assert verify_policy(device_id, child_id, 3, data, sig)
    assert verify_policy_signature(device_key_hex, child_id, 3, data, sig)

    cache = SQLiteCache(tmp_path / "agent.db")
    try:
        enforcer = PolicyEnforcer(cache)
        tampered = copy.deepcopy(data)
        tampered["quota_weekday_min"] = 999  # kẻ tấn công sửa quota

        accepted_tampered = enforcer.apply_remote_policy(
            {"up_to_date": False, "child_id": child_id, "version": 3, "data": tampered, "signature": sig},
            device_key_hex,
        )
        assert not accepted_tampered
        assert enforcer.version == 0  # giữ nguyên trạng thái an toàn

        accepted_valid = enforcer.apply_remote_policy(
            {"up_to_date": False, "child_id": child_id, "version": 3, "data": data, "signature": sig},
            device_key_hex,
        )
        assert accepted_valid
        assert enforcer.version == 3
    finally:
        cache.close()


def test_nt6_mandatory_always_allowed_cannot_be_blocked_server_or_agent():
    """NT6: Tổng đài 111 và cổng trường học không bao giờ bị chặn ở cả Server lẫn Agent."""
    mandatory = always_allowed_domains()
    assert "tongdai111.vn" in mandatory
    assert "moet.gov.vn" in mandatory

    # Server effective_data tự gỡ tên miền NT6 nếu lọt vào blocked_domains và gộp vào allowed_domains
    eff = effective_data({"blocked_domains": ["tongdai111.vn", "sub.moet.gov.vn", "tiktok.com"], "allowed_domains": []})
    assert "tongdai111.vn" not in eff["blocked_domains"]
    assert "sub.moet.gov.vn" not in eff["blocked_domains"]
    assert "tiktok.com" in eff["blocked_domains"]
    assert "tongdai111.vn" in eff["allowed_domains"]

    # Phòng thủ lớp 2 ở Agent BlocklistManager dù policy truyền xuống có chứa tên miền NT6
    bl = BlocklistManager()
    bl.update_policy({"blocked_domains": ["tongdai111.vn", "sub.treem.gov.vn"], "allowed_domains": []})
    d1 = bl.evaluate("tongdai111.vn")
    d2 = bl.evaluate("help.treem.gov.vn")
    assert d1.action == "allow" and d1.reason == "mandatory_allow"
    assert d2.action == "allow" and d2.reason == "mandatory_allow"


def test_api_rejects_blocking_nt6_domain_with_422(parent_client: TestClient):
    """Phụ huynh cố đưa tên miền NT6 vào blocked_domains qua API -> Server từ chối 422 (NT6)."""
    child = parent_client.post("/children", json={"display_name": "Bé An"}).json()
    res = parent_client.put(
        f"/policy/children/{child['id']}",
        json={"blocked_domains": ["tongdai111.vn"]},
    )
    assert res.status_code == 422
