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


def test_age_group_ranges_match_between_server_and_agent(tmp_path):
    """4 nhóm tuổi (6-8, 9-11, 12-14, 15-17) đồng bộ hạn mức + preset web/app/lịch giữa Server và Agent."""
    from datetime import datetime
    from app.api.web import AGE_GROUP_LABELS as SRV_LABELS
    from app.services.policy_service import (
        AGE_GROUP_DEFAULTS as SRV_DEFAULTS,
        AGE_GROUP_POLICY_PRESETS as SRV_PRESETS,
        default_policy_data as srv_default_policy_data,
    )
    from ogk_agent.enforcer.policy import (
        AGE_GROUP_DEFAULTS as AGT_DEFAULTS,
        AGE_GROUP_LABELS as AGT_LABELS,
        AGE_GROUP_POLICY_PRESETS as AGT_PRESETS,
        VALID_AGE_GROUPS,
        default_policy_data,
    )
    from ogk_agent.tray_ui.theme import AGE_GROUP_DEFAULTS as UI_DEFAULTS, AGE_GROUP_LABELS as UI_LABELS

    assert VALID_AGE_GROUPS == ("6-8", "9-11", "12-14", "15-17")
    assert SRV_DEFAULTS == AGT_DEFAULTS == UI_DEFAULTS
    assert SRV_LABELS == AGT_LABELS == UI_LABELS
    assert SRV_PRESETS == AGT_PRESETS

    expected_quotas = {
        "6-8": (60, 120),
        "9-11": (90, 180),
        "12-14": (120, 180),
        "15-17": (150, 240),
    }

    device_id = "dev-age-001"
    child_id = "child-age-001"
    device_key_hex = derive_device_key(device_id).hex()
    mon_dt = datetime(2026, 12, 14, 10, 0)

    for age_grp, (exp_wd, exp_we) in expected_quotas.items():
        d = default_policy_data(age_grp)
        assert d == srv_default_policy_data(age_grp)
        assert SRV_DEFAULTS[age_grp]["daily_limit_min"] == exp_wd
        assert d["quota_weekday_min"] == exp_wd
        assert d["quota_weekend_min"] == exp_we

        cache = SQLiteCache(tmp_path / f"age_{age_grp}.db")
        try:
            enf = PolicyEnforcer(cache, age_group=age_grp)
            assert enf.age_group == age_grp
            assert enf.daily_limit_min == exp_wd
            assert enf.daily_quota_sec(mon_dt) == exp_wd * 60

            sig = sign_policy(device_id, child_id, 2, d)
            assert enf.apply_remote_policy(
                {
                    "up_to_date": False,
                    "child_id": child_id,
                    "age_group": age_grp,
                    "version": 2,
                    "data": d,
                    "signature": sig,
                },
                device_key_hex,
            )

            enf2 = PolicyEnforcer(cache)
            assert enf2.load_cached(device_key_hex) is True
            assert enf2.age_group == age_grp
            assert enf2.daily_limit_min == exp_wd
            assert enf2.data["blocked_categories"] == SRV_PRESETS[age_grp]["blocked_categories"]
            assert enf2.data["category_budgets_min"] == SRV_PRESETS[age_grp]["category_budgets_min"]
            assert enf2.data["apps"] == SRV_PRESETS[age_grp]["apps"]
        finally:
            cache.close()


def test_age_group_web_app_schedule_differentiation(tmp_path):
    """Phân hóa rõ mức chặn web/app và khung giờ giữa 6-8, 9-11, 12-14 và 15-17."""
    from ogk_agent.enforcer.policy import default_policy_data

    p68 = default_policy_data("6-8")
    p911 = default_policy_data("9-11")
    p1214 = default_policy_data("12-14")
    p1517 = default_policy_data("15-17")

    assert p68["blocked_categories"] == ["social_media", "inappropriate", "games"]
    assert p68["category_budgets_min"] == {"entertainment": 30}
    assert [a["name"] for a in p68["apps"]] == ["discord.exe", "roblox.exe", "steam.exe"]
    assert p68["schedule"][0][39] == "1" and p68["schedule"][0][40] == "0"  # T2-T6 tới 20:00

    assert p911["blocked_categories"] == ["social_media", "inappropriate"]
    assert p911["category_budgets_min"] == {}
    assert p911["apps"] == []
    assert p911["schedule"][0][41] == "1" and p911["schedule"][0][42] == "0"  # T2-T6 tới 21:00

    assert p1214["blocked_categories"] == ["social_media", "inappropriate"]
    assert p1214["category_budgets_min"] == {"games": 45, "entertainment": 60}
    assert [a["name"] for a in p1214["apps"]] == ["steam.exe"]
    assert p1214["schedule"][0][13] == "1" and p1214["schedule"][0][44] == "0"  # T2-T6: 06:30-22:00

    assert p1517["blocked_categories"] == ["inappropriate"]
    assert p1517["category_budgets_min"] == {"social_media": 45, "games": 60, "entertainment": 90}
    assert p1517["apps"] == []
    assert p1517["schedule"][0][12] == "1" and p1517["schedule"][0][46] == "0"  # T2-T6: 06:00-23:00

    cache = SQLiteCache(tmp_path / "switch_age.db")
    try:
        enf = PolicyEnforcer(cache, age_group="6-8")
        assert enf.data["blocked_categories"] == p68["blocked_categories"]
        enf.set_age_group("12-14", reset_defaults=True)
        assert enf.data["quota_weekday_min"] == 120
        assert enf.data["category_budgets_min"] == {"games": 45, "entertainment": 60}
        assert [a["name"] for a in enf.data["apps"]] == ["steam.exe"]
    finally:
        cache.close()


def test_domain_block_and_allow_api_reconciles_conflicts_and_protects_nt6(parent_client: TestClient):
    """API /domains/allow & /domains/block + PUT /policy đồng bộ danh sách chặn/cho phép và giữ NT6."""
    child = parent_client.post("/children", json={"display_name": "Bé Minh", "age_group": "9-11"}).json()
    cid = child["id"]

    # 1. Mở chặn facebook.com (sau khi từng bị nhóm social_media chặn)
    res_allow = parent_client.post(f"/policy/children/{cid}/domains/allow", json={"domain": "Facebook.com."})
    assert res_allow.status_code == 200
    body_allow = res_allow.json()
    assert body_allow["domain"] == "facebook.com"
    assert "facebook.com" in body_allow["data"]["allowed_domains"]
    assert "facebook.com" not in body_allow["data"]["blocked_domains"]

    # 2. Thêm facebook.com và tên miền riêng custom-evil.example vào mục chặn riêng -> tự gỡ khỏi allowed_domains
    res_blk_fb = parent_client.post(f"/policy/children/{cid}/domains/block", json={"domain": "facebook.com"})
    assert res_blk_fb.status_code == 200
    body_blk_fb = res_blk_fb.json()
    assert "facebook.com" in body_blk_fb["data"]["blocked_domains"]
    assert "facebook.com" not in body_blk_fb["data"]["allowed_domains"]

    res_blk_custom = parent_client.post(f"/policy/children/{cid}/domains/block", json={"domain": "custom-evil.example"})
    assert res_blk_custom.status_code == 200
    assert "custom-evil.example" in res_blk_custom.json()["data"]["blocked_domains"]

    # 3. PUT /policy gửi trùng tên miền ở cả 2 ô -> ưu tiên giữ trong blocked_domains
    res_put = parent_client.put(
        f"/policy/children/{cid}",
        json={"allowed_domains": ["facebook.com", "scratch.mit.edu"], "blocked_domains": ["facebook.com"]},
    )
    assert res_put.status_code == 200
    put_data = res_put.json()["data"]
    assert "facebook.com" in put_data["blocked_domains"]
    assert "facebook.com" not in put_data["allowed_domains"]
    assert "scratch.mit.edu" in put_data["allowed_domains"]

    # 4. Từ chối URL không hợp lệ & tên miền miễn chặn NT6 với 422
    assert parent_client.post(f"/policy/children/{cid}/domains/block", json={"domain": "https://facebook.com/a"}).status_code == 422
    assert parent_client.post(f"/policy/children/{cid}/domains/block", json={"domain": "tongdai111.vn"}).status_code == 422
    assert parent_client.post(f"/policy/children/{cid}/domains/block", json={"domain": "sub.moet.gov.vn"}).status_code == 422


def test_blocklist_specificity_custom_block_vs_allowed_subdomain():
    """Blocklist ưu tiên quy tắc cụ thể hơn (gaming.facebook.com chặn dù facebook.com mở) và chặn khi trùng."""
    bl = BlocklistManager()
    bl.update_policy(
        {
            "blocked_categories": ["social_media"],
            "allowed_domains": ["facebook.com"],
            "blocked_domains": ["gaming.facebook.com"],
        }
    )
    assert bl.evaluate("facebook.com").action == "allow"
    assert bl.evaluate("www.facebook.com").action == "allow"
    d_gaming = bl.evaluate("gaming.facebook.com")
    assert d_gaming.action == "block" and d_gaming.reason == "blocked_domain"

    # Nếu cùng cấp tên miền xuất hiện ở cả hai danh sách -> chặn riêng được ưu tiên (trừ NT6)
    bl.update_policy(
        {
            "allowed_domains": ["example.test", "tongdai111.vn"],
            "blocked_domains": ["example.test", "tongdai111.vn"],
        }
    )
    assert bl.evaluate("example.test").action == "block"
    assert bl.evaluate("tongdai111.vn").action == "allow"

    # Case từ UI: Ngoại lệ có www.facebook.com nhưng Tên miền chặn riêng có facebook.com -> chặn trọn bộ
    bl.update_policy(
        {
            "blocked_categories": [],
            "allowed_domains": ["www.facebook.com"],
            "blocked_domains": ["facebook.com"],
        }
    )
    assert bl.evaluate("facebook.com").action == "block"
    assert bl.evaluate("www.facebook.com").action == "block"
    assert bl.evaluate("m.facebook.com").action == "block"


def test_add_delete_block_domain_api_includes_root_and_subdomains(parent_client: TestClient):
    """API thêm/xóa domain chặn: thêm subdomain tự chặn thêm domain gốc, xóa gỡ sạch và bảo vệ NT6 (.edu.vn/.vn)."""
    child = parent_client.post("/children", json={"display_name": "Bé Danh", "age_group": "9-11"}).json()
    cid = child["id"]

    # 1. Thêm subdomain www.example.com -> tự chặn thêm domain gốc example.com và xóa mọi ngoại lệ thuộc nó
    parent_client.post(f"/policy/children/{cid}/domains/allow", json={"domain": "api.example.com"})
    r_add = parent_client.post(f"/policy/children/{cid}/domains/block", json={"domain": "www.example.com"})
    assert r_add.status_code == 200
    body_add = r_add.json()
    assert body_add["root_domain"] == "example.com"
    assert {"example.com", "www.example.com"}.issubset(set(body_add["data"]["blocked_domains"]))
    assert "api.example.com" not in body_add["data"]["allowed_domains"]

    # Kiểm tra GET /domains
    r_get = parent_client.get(f"/policy/children/{cid}/domains")
    assert r_get.status_code == 200
    assert "example.com" in r_get.json()["blocked_domains"]

    # 2. Xóa bằng query ?domain=www.example.com -> gỡ sạch cả subdomain lẫn domain gốc đi kèm
    r_del_sub = parent_client.delete(f"/policy/children/{cid}/domains/block?domain=www.example.com")
    assert r_del_sub.status_code == 200
    assert set(r_del_sub.json()["removed_domains"]) == {"example.com", "www.example.com"}
    assert "example.com" not in r_del_sub.json()["data"]["blocked_domains"]

    # 3. Thêm 2 subdomain + xóa domain gốc qua JSON body -> gỡ toàn bộ example.com & subdomain
    parent_client.post(f"/policy/children/{cid}/domains/block", json={"domain": "www.example.com"})
    parent_client.post(f"/policy/children/{cid}/domains/block", json={"domain": "m.example.com"})
    r_del_root = parent_client.request(
        "DELETE",
        f"/policy/children/{cid}/domains/block",
        json={"domain": "example.com"},
    )
    assert r_del_root.status_code == 200
    assert set(r_del_root.json()["removed_domains"]) == {"example.com", "m.example.com", "www.example.com"}
    assert r_del_root.json()["data"]["blocked_domains"] == []

    # 4. Đuôi ccTLD cấp 2 (.com.vn, .edu.vn): sub.shop.com.vn trích gốc là shop.com.vn (không cắt nhầm thành com.vn)
    r_vn = parent_client.post(f"/policy/children/{cid}/domains/block", json={"domain": "sub.shop.com.vn"})
    assert r_vn.status_code == 200
    assert r_vn.json()["root_domain"] == "shop.com.vn"
    assert "com.vn" not in r_vn.json()["data"]["blocked_domains"]
    assert {"shop.com.vn", "sub.shop.com.vn"}.issubset(set(r_vn.json()["data"]["blocked_domains"]))

    # NT6 bảo vệ cả subdomain của trường .edu.vn trong danh sách miễn chặn
    assert parent_client.post(f"/policy/children/{cid}/domains/block", json={"domain": "sub.hanoi.edu.vn"}).status_code == 422

    # 5. DELETE /domains/allow gỡ ngoại lệ
    parent_client.post(f"/policy/children/{cid}/domains/allow", json={"domain": "scratch.mit.edu"})
    r_del_allow = parent_client.delete(f"/policy/children/{cid}/domains/allow?domain=scratch.mit.edu")
    assert r_del_allow.status_code == 200
    assert "scratch.mit.edu" not in r_del_allow.json()["data"]["allowed_domains"]
