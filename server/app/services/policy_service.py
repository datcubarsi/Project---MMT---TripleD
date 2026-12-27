"""Lược đồ và logic chính sách: mặc định cho trẻ 6-11 tuổi, kiểm tra hợp lệ, danh sách miễn chặn (NT6)."""
import json
import logging
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.config import settings
from app.db import utcnow
from app.models.audit import AuditLog
from app.models.child import Child, DEFAULT_AGE_GROUP
from app.models.policy import Policy
from app.services.audit import write_audit
from app.services.policy_signer import policy_tamper_hash, sign_db_policy, verify_db_policy

log = logging.getLogger("ogk.policy")

AGE_GROUP_DEFAULTS: dict[str, dict[str, int]] = {
    "6-8": {"daily_limit_min": 60, "quota_weekday_min": 60, "quota_weekend_min": 120},
    "9-11": {"daily_limit_min": 90, "quota_weekday_min": 90, "quota_weekend_min": 180},
    "12-14": {"daily_limit_min": 120, "quota_weekday_min": 120, "quota_weekend_min": 180},
    "15-17": {"daily_limit_min": 150, "quota_weekday_min": 150, "quota_weekend_min": 240},
}


def defaults_for_age_group(age_group: str | None) -> dict[str, int]:
    return AGE_GROUP_DEFAULTS.get(age_group or "", AGE_GROUP_DEFAULTS[DEFAULT_AGE_GROUP])

Category = Literal["education", "entertainment", "social_media", "games", "inappropriate", "uncategorized"]

_HOST = re.compile(r"^[a-z0-9]([a-z0-9.\-]{0,251}[a-z0-9])?$")
_APP = re.compile(r"^[A-Za-z0-9._ \-]{1,100}$")
_SHA256 = re.compile(r"^[a-f0-9]{64}$")

# NT6: luôn được phép, không ai (kể cả phụ huynh) chặn được. Cần đối chiếu lại tên miền thực tế trước khi nộp
# và thêm cổng thông tin trường học qua biến môi trường OGK_ALWAYS_ALLOWED.
_BUILTIN_ALWAYS_ALLOWED = (
    "tongdai111.vn",
    "treem.gov.vn",
    "moet.gov.vn",
    "moh.gov.vn",
    "chinhphu.vn",
    "hcm.edu.vn",
    "hanoi.edu.vn",
    "danang.edu.vn",
    "vnedu.vn",
    "smas.edu.vn",
)


def always_allowed_domains() -> tuple[str, ...]:
    extra = [d.strip().lower() for d in settings.extra_always_allowed_domains.split(",") if d.strip()]
    return tuple(sorted(set(_BUILTIN_ALWAYS_ALLOWED) | set(extra)))


def _schedule_window(wd_start: int, wd_end: int, we_start: int, we_end: int) -> list[str]:
    def day(first: int, last: int) -> str:  
        return "".join("1" if first <= i < last else "0" for i in range(48))

    return [day(wd_start, wd_end)] * 5 + [day(we_start, we_end)] * 2


def _default_schedule() -> list[str]:
    return _schedule_window(14, 42, 14, 44)  


AGE_GROUP_POLICY_PRESETS: dict[str, dict] = {
    "6-8": {
        "schedule": _schedule_window(14, 40, 14, 42), 
        "app_mode": "blocklist",
        "apps": [
            {"name": "discord.exe", "sha256": None, "category": "social_media", "action": "block"},
            {"name": "roblox.exe", "sha256": None, "category": "games", "action": "block"},
            {"name": "steam.exe", "sha256": None, "category": "games", "action": "block"},
        ],
        "blocked_categories": ["social_media", "inappropriate", "games"],
        "category_budgets_min": {"entertainment": 30},
    },
    "9-11": {
        "schedule": _schedule_window(14, 42, 14, 44), 
        "app_mode": "blocklist",
        "apps": [],
        "blocked_categories": ["social_media", "inappropriate"],
        "category_budgets_min": {},
    },
    "12-14": {
        "schedule": _schedule_window(13, 44, 13, 45),  
        "app_mode": "blocklist",
        "apps": [{"name": "steam.exe", "sha256": None, "category": "games", "action": "block"}],
        "blocked_categories": ["social_media", "inappropriate"],
        "category_budgets_min": {"games": 45, "entertainment": 60},
    },
    "15-17": {
        "schedule": _schedule_window(12, 46, 12, 47),  
        "app_mode": "blocklist",
        "apps": [],
        "blocked_categories": ["inappropriate"],
        "category_budgets_min": {"social_media": 45, "games": 60, "entertainment": 90},
    },
}


def age_group_policy_preset(age_group: str | None) -> dict:
    """Trả về bản sao preset web/app/lịch mặc định theo nhóm tuổi."""
    key = age_group if age_group in AGE_GROUP_POLICY_PRESETS else DEFAULT_AGE_GROUP
    preset = AGE_GROUP_POLICY_PRESETS[key]
    return {
        "schedule": list(preset["schedule"]),
        "app_mode": preset["app_mode"],
        "apps": [dict(app) for app in preset["apps"]],
        "blocked_categories": list(preset["blocked_categories"]),
        "category_budgets_min": dict(preset["category_budgets_min"]),
    }


class AppRule(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    sha256: str | None = None  
    category: Category | None = None  
    action: Literal["allow", "limit", "block"] | None = None 

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        v = v.strip()
        if not _APP.match(v):
            raise ValueError("Tên ứng dụng chứa ký tự không hợp lệ.")
        return v

    @field_validator("sha256")
    @classmethod
    def _hash(cls, v: str | None) -> str | None:
        if v is None:
            return v
        v = v.strip().lower()
        if not _SHA256.match(v):
            raise ValueError("sha256 phải gồm 64 ký tự hex.")
        return v


class OfflinePolicy(BaseModel):
    """Quyết định thiết kế (cần bảo vệ khi vấn đáp): mất kết nối quá max_days thì fail_closed hay fail_open.
    Mặc định fail_closed: nếu không, trẻ chỉ cần rút mạng là thoát mọi giới hạn."""
    model_config = ConfigDict(extra="forbid")
    mode: Literal["fail_closed", "fail_open"] = "fail_closed"
    max_days: int = Field(3, ge=1, le=30)


class PolicyData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    quota_weekday_min: int = Field(90, ge=0, le=1440)
    quota_weekend_min: int = Field(180, ge=0, le=1440)
    schedule: list[str] = Field(default_factory=_default_schedule)  
    app_mode: Literal["blocklist", "allowlist"] = "blocklist"
    apps: list[AppRule] = Field(default_factory=list, max_length=500)
    blocked_domains: list[str] = Field(default_factory=list, max_length=5000)
    allowed_domains: list[str] = Field(default_factory=list, max_length=2000)
    # Mặc định cho trẻ 6-11 tuổi: chặn mạng xã hội và nội dung không phù hợp lứa tuổi
    blocked_categories: list[Category] = Field(default_factory=lambda: ["social_media", "inappropriate"])
    category_budgets_min: dict[Category, int] = Field(default_factory=dict)  
    offline: OfflinePolicy = Field(default_factory=OfflinePolicy)

    @field_validator("schedule")
    @classmethod
    def _schedule(cls, v: list[str]) -> list[str]:
        if len(v) != 7 or any(len(row) != 48 or set(row) - {"0", "1"} for row in v):
            raise ValueError("schedule phải gồm 7 chuỗi, mỗi chuỗi 48 ký tự '0' hoặc '1'.")
        return v

    @field_validator("blocked_domains", "allowed_domains")
    @classmethod
    def _domains(cls, v: list[str]) -> list[str]:
        out = set()
        for d in v:
            d = d.strip().lower().rstrip(".")
            if not _HOST.match(d):
                raise ValueError(f"Tên miền không hợp lệ: {d!r}")
            out.add(d)
        return sorted(out)

    @field_validator("category_budgets_min")
    @classmethod
    def _budgets(cls, v: dict) -> dict:
        if any(m < 0 or m > 1440 for m in v.values()):
            raise ValueError("Ngân sách theo nhóm phải trong khoảng 0-1440 phút.")
        return v


def default_policy_data(age_group: str | None = None) -> dict:
    d = defaults_for_age_group(age_group)
    p = age_group_policy_preset(age_group)
    return PolicyData(
        quota_weekday_min=d["quota_weekday_min"],
        quota_weekend_min=d["quota_weekend_min"],
        schedule=p["schedule"],
        app_mode=p["app_mode"],
        apps=p["apps"],
        blocked_categories=p["blocked_categories"],
        category_budgets_min=p["category_budgets_min"],
    ).model_dump()


_SECOND_LEVEL_SUFFIXES: frozenset[str] = frozenset({
    "com.vn", "net.vn", "org.vn", "edu.vn", "gov.vn", "int.vn",
    "ac.vn", "biz.vn", "info.vn", "name.vn", "pro.vn", "health.vn",
    "co.uk", "org.uk", "ac.uk", "gov.uk", "net.uk",
    "com.au", "net.au", "org.au", "edu.au", "gov.au",
    "co.jp", "ne.jp", "or.jp", "ac.jp", "go.jp",
    "co.kr", "or.kr", "ne.kr",
    "com.sg", "com.tw", "com.hk", "com.cn", "co.id", "com.my", "co.th", "com.ph", "com.br", "co.in",
})


def _covered(domain: str, parent: str) -> bool:
    return domain == parent or domain.endswith("." + parent)


def mandatory_conflicts(data: dict) -> list[str]:
    """Các tên miền bị đặt vào danh sách chặn nhưng thuộc danh sách miễn chặn vĩnh viễn."""
    return sorted(d for d in data.get("blocked_domains", []) for m in always_allowed_domains() if _covered(d, m))


def normalize_domain_host(raw: str) -> str:
    """Chuẩn hóa và kiểm tra định dạng tên miền (không chứa giao thức hay đường dẫn)."""
    dom = (raw or "").strip().lower().rstrip(".")
    if not _HOST.match(dom):
        raise ValueError("Tên miền không hợp lệ (chỉ nhập hostname, VD: facebook.com, không gồm https://).")
    return dom


def extract_root_domain(domain: str) -> str:
    """Trích tên miền gốc từ subdomain (VD: 'www.example.com' -> 'example.com', 'a.shop.com.vn' -> 'shop.com.vn')."""
    dom = normalize_domain_host(domain)
    parts = dom.split(".")
    if len(parts) <= 2:
        return dom
    if ".".join(parts[-2:]) in _SECOND_LEVEL_SUFFIXES and len(parts) >= 3:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def expand_blocked_domains(domains: list[str], *, include_root: bool = True) -> list[str]:
    """Chuẩn hóa danh sách chặn và tự bổ sung tên miền gốc để chặn trọn bộ domain gốc lẫn mọi subdomain."""
    out: set[str] = set()
    for raw in domains:
        if not raw or not str(raw).strip():
            continue
        dom = normalize_domain_host(str(raw))
        out.add(dom)
        if include_root:
            out.add(extract_root_domain(dom))
    return sorted(out)


def reconcile_domain_lists(data: dict[str, Any], *, prefer: Literal["block", "allow"] = "block") -> dict[str, Any]:
    """Loại bỏ xung đột giữa `blocked_domains` và `allowed_domains` theo mức ưu tiên chỉ định."""
    out = dict(data)
    blocked = sorted({(d or "").strip().lower().rstrip(".") for d in (out.get("blocked_domains") or []) if d and d.strip()})
    allowed = sorted({(d or "").strip().lower().rstrip(".") for d in (out.get("allowed_domains") or []) if d and d.strip()})
    if prefer == "block":
        # Khi thêm vào mục chặn riêng: gỡ chính tên miền đó và các subdomain nằm trong nó khỏi danh sách cho phép
        allowed = [a for a in allowed if not any(_covered(a, b) for b in blocked)]
    else:
        # Khi phụ huynh mở khóa / duyệt false_block: gỡ chính tên miền đó và subdomain của nó khỏi mục chặn riêng
        blocked = [b for b in blocked if not any(_covered(b, a) for a in allowed)]
    out["blocked_domains"] = blocked
    out["allowed_domains"] = allowed
    return out


def effective_data(data: dict) -> dict:
    """Bản gửi cho agent: luôn gộp danh sách miễn chặn và loại mọi mục chặn đè lên nó."""
    out = dict(data)
    mandatory = always_allowed_domains()
    out["allowed_domains"] = sorted(set(data.get("allowed_domains", [])) | set(mandatory))
    out["blocked_domains"] = [d for d in data.get("blocked_domains", []) if not any(_covered(d, m) for m in mandatory)]
    return out


@dataclass
class PolicyIntegrityResult:
    valid: bool
    tampered: bool
    valid_version: int
    valid_data: dict[str, Any]
    tampered_version: int | None = None
    tampered_data: dict[str, Any] | None = None
    changed_fields: list[str] = field(default_factory=list)
    reason: str | None = None
    detected_at: datetime | None = None
    message: str | None = None

    def to_alert_dict(self) -> dict[str, Any] | None:
        if not self.tampered:
            return None
        return {
            "tampered": True,
            "reason": self.reason or "invalid_signature",
            "message": self.message or "Chữ ký chính sách trong cơ sở dữ liệu không hợp lệ! Có người đã chỉnh sửa policy trái phép.",
            "changed_fields": list(self.changed_fields),
            "valid_version": self.valid_version,
            "tampered_version": self.tampered_version,
            "detected_at": (self.detected_at.isoformat() + "Z") if self.detected_at else None,
        }


_POLICY_FIELD_LABELS: dict[str, str] = {
    "quota_weekday_min": "Hạn mức ngày thường",
    "quota_weekend_min": "Hạn mức cuối tuần",
    "schedule": "Khung thời gian học/được dùng máy",
    "app_mode": "Chế độ kiểm soát ứng dụng",
    "apps": "Danh sách quy tắc ứng dụng",
    "blocked_domains": "Tên miền chặn riêng",
    "allowed_domains": "Tên miền ngoại lệ cho phép",
    "blocked_categories": "Nhóm web bị chặn",
    "category_budgets_min": "Giới hạn giờ theo nhóm web",
    "offline": "Quy tắc khi mất mạng",
    "version": "Phiên bản chính sách",
    "signature": "Chữ ký HMAC",
}


def policy_field_label(field_name: str) -> str:
    return _POLICY_FIELD_LABELS.get(field_name, field_name)


def seal_policy(pol: Policy) -> None:
    """Ký HMAC cho bản ghi policy hiện tại và lưu bản chụp hợp lệ (mã hóa AES-GCM)."""
    sig = sign_db_policy(pol.child_id, int(pol.version), pol.data)
    snapshot = {
        "child_id": pol.child_id,
        "version": int(pol.version),
        "data": pol.data,
        "signature": sig,
    }
    pol.signature = sig
    pol.signed_snapshot = json.dumps(snapshot, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    pol.tamper_detected_at = None
    pol.tamper_signature_hash = None


def _load_valid_snapshot(pol: Policy) -> tuple[int, dict[str, Any]] | None:
    raw = pol.signed_snapshot
    if not raw:
        return None
    try:
        snap = json.loads(raw)
        if not isinstance(snap, dict):
            return None
        snap_child = snap.get("child_id")
        snap_ver = snap.get("version")
        snap_data = snap.get("data")
        snap_sig = snap.get("signature")
        if snap_child != pol.child_id or not isinstance(snap_ver, int) or not isinstance(snap_data, dict):
            return None
        if not verify_db_policy(pol.child_id, snap_ver, snap_data, snap_sig):
            return None
        return snap_ver, snap_data
    except Exception:
        return None


def _recover_from_audit(db: Session, child_id: str) -> tuple[int, dict[str, Any]] | None:
    row = db.scalar(
        select(AuditLog)
        .where(
            AuditLog.target == f"child:{child_id}",
            AuditLog.action == "policy.update",
        )
        .order_by(desc(AuditLog.id))
        .limit(1)
    )
    if row is not None and isinstance(row.new_value, dict) and "quota_weekday_min" in row.new_value:
        return 1, dict(row.new_value)
    return None


def _diff_policy_fields(
    valid_version: int,
    valid_data: dict[str, Any],
    cur_version: Any,
    cur_data: Any,
    cur_signature: str | None,
) -> list[str]:
    changed: list[str] = []
    if cur_version != valid_version:
        changed.append("version")
    if isinstance(cur_data, dict):
        all_keys = sorted(set(valid_data.keys()) | set(cur_data.keys()))
        for key in all_keys:
            if valid_data.get(key) != cur_data.get(key):
                changed.append(key)
    else:
        changed.append("data")
    if not changed:
        if not cur_signature:
            changed.append("signature")
        else:
            changed.append("signature")
    return changed


def verify_and_audit_policy(
    db: Session,
    pol: Policy,
    *,
    ip: str = "db-integrity",
    actor_id: str | None = None,
    source: str = "server",
) -> PolicyIntegrityResult:
    """Xác thực chữ ký HMAC của policy trong DB; nếu bị sửa trái phép:
    - Log lỗi nghiêm trọng trên server console
    - Ghi toàn bộ chỉnh sửa không hợp lệ vào AuditLog (mỗi trạng thái sửa mới ghi 1 dòng)
    - Trả về bản policy hợp lệ gần nhất để Agent & Dashboard KHÔNG hiển thị dữ liệu bị sửa.
    """
    raw_data = pol.data if isinstance(pol.data, dict) else {}
    cur_version = int(pol.version) if isinstance(pol.version, int) else 0
    if pol.signature and verify_db_policy(pol.child_id, cur_version, raw_data, pol.signature):
        if pol.tamper_detected_at is not None or pol.tamper_signature_hash is not None:
            pol.tamper_detected_at = None
            pol.tamper_signature_hash = None
            db.flush()
        return PolicyIntegrityResult(
            valid=True,
            tampered=False,
            valid_version=cur_version,
            valid_data=dict(raw_data),
        )

    reason = "missing_signature" if not pol.signature else "invalid_signature"
    snap = _load_valid_snapshot(pol)
    if snap is not None:
        valid_version, valid_data = snap
    else:
        audit_fb = _recover_from_audit(db, pol.child_id)
        if audit_fb is not None:
            valid_version, valid_data = audit_fb
        else:
            child = db.get(Child, pol.child_id)
            age_group = child.age_group if child is not None else DEFAULT_AGE_GROUP
            valid_version, valid_data = 1, default_policy_data(age_group)

    changed_fields = _diff_policy_fields(valid_version, valid_data, pol.version, pol.data, pol.signature)
    field_labels = [policy_field_label(f) for f in changed_fields]
    message = (
        "CẢNH BÁO: Phát hiện có người đã chỉnh sửa policy không hợp lệ trong cơ sở dữ liệu "
        f"(chữ ký HMAC không khớp tại: {', '.join(field_labels)}). "
        "Hệ thống giữ nguyên chính sách hợp lệ gần nhất và đã ghi nhận vào nhật ký kiểm toán."
    )

    now = utcnow()
    t_hash = policy_tamper_hash(pol.version, pol.data, pol.signature)
    if t_hash != pol.tamper_signature_hash:
        log.error(
            "CHỮ KÝ POLICY KHÔNG HỢP LỆ (child_id=%s, db_version=%s, valid_version=%s, source=%s, reason=%s, changed_fields=%s)",
            pol.child_id,
            pol.version,
            valid_version,
            source,
            reason,
            changed_fields,
        )
        old_payload = {
            "version": valid_version,
            **valid_data,
        }
        new_payload: dict[str, Any] = {
            "version": pol.version,
            "reason": reason,
            "source": source,
            "changed_fields": changed_fields,
            "changed_field_labels": field_labels,
            "tampered_signature": pol.signature,
            "tampered_data": pol.data if isinstance(pol.data, dict) else {"raw": str(pol.data)},
        }
        if isinstance(pol.data, dict):
            new_payload["diff"] = {
                f: {
                    "valid": valid_data.get(f) if f != "version" else valid_version,
                    "tampered": pol.data.get(f) if f != "version" else pol.version,
                }
                for f in changed_fields
                if f != "signature"
            }
        write_audit(
            db,
            action="policy.tamper_detected",
            ip=ip,
            actor_id=actor_id,
            target=f"child:{pol.child_id}",
            old=old_payload,
            new=new_payload,
        )
        pol.tamper_detected_at = now
        pol.tamper_signature_hash = t_hash
        db.flush()

    return PolicyIntegrityResult(
        valid=False,
        tampered=True,
        valid_version=valid_version,
        valid_data=dict(valid_data),
        tampered_version=pol.version if isinstance(pol.version, int) else None,
        tampered_data=dict(pol.data) if isinstance(pol.data, dict) else None,
        changed_fields=changed_fields,
        reason=reason,
        detected_at=pol.tamper_detected_at or now,
        message=message,
    )


def get_or_create_policy(db: Session, child_id: str, age_group: str | None = None) -> Policy:
    pol = db.get(Policy, child_id)
    if pol is None:
        if age_group is None:
            child = db.get(Child, child_id)
            age_group = child.age_group if child is not None else DEFAULT_AGE_GROUP
        pol = Policy(child_id=child_id, version=1, data=default_policy_data(age_group), updated_at=utcnow())
        seal_policy(pol)
        db.add(pol)
        db.flush()
    return pol


def apply_policy(
    db: Session,
    child_id: str,
    new_data: dict,
    actor_id: str,
    *,
    ip: str = "unknown",
    source: str = "api.apply_policy",
) -> tuple[dict, Policy]:
    """Ghi chính sách mới, tăng version và ký HMAC. Trả (dữ liệu hợp lệ cũ, bản ghi mới). Người gọi tự ghi audit và commit."""
    pol = get_or_create_policy(db, child_id)
    integrity = verify_and_audit_policy(db, pol, ip=ip, actor_id=actor_id, source=source)
    old = integrity.valid_data
    base_ver = max(int(pol.version) if isinstance(pol.version, int) else 0, integrity.valid_version)
    pol.data = new_data          
    pol.version = base_ver + 1
    pol.updated_at = utcnow()
    pol.updated_by = actor_id
    seal_policy(pol)
    return old, pol
