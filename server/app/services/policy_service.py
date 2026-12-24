"""Lược đồ và logic chính sách: mặc định cho trẻ 6-11 tuổi, kiểm tra hợp lệ, danh sách miễn chặn (NT6)."""
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.orm import Session

from app.config import settings
from app.db import utcnow
from app.models.child import Child, DEFAULT_AGE_GROUP
from app.models.policy import Policy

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
    def day(first: int, last: int) -> str:  # 48 khe 30 phút; '1' = được dùng máy
        return "".join("1" if first <= i < last else "0" for i in range(48))

    return [day(wd_start, wd_end)] * 5 + [day(we_start, we_end)] * 2


def _default_schedule() -> list[str]:
    return _schedule_window(14, 42, 14, 44)  # T2-T6: 07:00-21:00; T7-CN: 07:00-22:00


AGE_GROUP_POLICY_PRESETS: dict[str, dict] = {
    "6-8": {
        "schedule": _schedule_window(14, 40, 14, 42),  # 07:00-20:00 / 07:00-21:00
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
        "schedule": _schedule_window(14, 42, 14, 44),  # 07:00-21:00 / 07:00-22:00
        "app_mode": "blocklist",
        "apps": [],
        "blocked_categories": ["social_media", "inappropriate"],
        "category_budgets_min": {},
    },
    "12-14": {
        "schedule": _schedule_window(13, 44, 13, 45),  # 06:30-22:00 / 06:30-22:30
        "app_mode": "blocklist",
        "apps": [{"name": "steam.exe", "sha256": None, "category": "games", "action": "block"}],
        "blocked_categories": ["social_media", "inappropriate"],
        "category_budgets_min": {"games": 45, "entertainment": 60},
    },
    "15-17": {
        "schedule": _schedule_window(12, 46, 12, 47),  # 06:00-23:00 / 06:00-23:30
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
    sha256: str | None = None  # đối chiếu mã băm tệp thực thi, để đổi tên tệp vẫn nhận diện được
    category: Category | None = None  # phân nhóm ứng dụng (education, games, entertainment...) để đếm ngân sách độc lập
    action: Literal["allow", "limit", "block"] | None = None  # allow | limit (theo ngân sách nhóm) | block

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
    schedule: list[str] = Field(default_factory=_default_schedule)  # ma trận 7x48, hàng 0 = Thứ Hai
    app_mode: Literal["blocklist", "allowlist"] = "blocklist"
    apps: list[AppRule] = Field(default_factory=list, max_length=500)
    blocked_domains: list[str] = Field(default_factory=list, max_length=5000)
    allowed_domains: list[str] = Field(default_factory=list, max_length=2000)
    # Mặc định cho trẻ 6-11 tuổi: chặn mạng xã hội và nội dung không phù hợp lứa tuổi
    blocked_categories: list[Category] = Field(default_factory=lambda: ["social_media", "inappropriate"])
    category_budgets_min: dict[Category, int] = Field(default_factory=dict)  # ví dụ {"games": 45}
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


def _covered(domain: str, parent: str) -> bool:
    return domain == parent or domain.endswith("." + parent)


def mandatory_conflicts(data: dict) -> list[str]:
    """Các tên miền bị đặt vào danh sách chặn nhưng thuộc danh sách miễn chặn vĩnh viễn."""
    return sorted(d for d in data.get("blocked_domains", []) for m in always_allowed_domains() if _covered(d, m))


def effective_data(data: dict) -> dict:
    """Bản gửi cho agent: luôn gộp danh sách miễn chặn và loại mọi mục chặn đè lên nó."""
    out = dict(data)
    mandatory = always_allowed_domains()
    out["allowed_domains"] = sorted(set(data.get("allowed_domains", [])) | set(mandatory))
    out["blocked_domains"] = [d for d in data.get("blocked_domains", []) if not any(_covered(d, m) for m in mandatory)]
    return out


def get_or_create_policy(db: Session, child_id: str, age_group: str | None = None) -> Policy:
    pol = db.get(Policy, child_id)
    if pol is None:
        if age_group is None:
            child = db.get(Child, child_id)
            age_group = child.age_group if child is not None else DEFAULT_AGE_GROUP
        pol = Policy(child_id=child_id, version=1, data=default_policy_data(age_group), updated_at=utcnow())
        db.add(pol)
        db.flush()
    return pol


def apply_policy(db: Session, child_id: str, new_data: dict, actor_id: str) -> tuple[dict, Policy]:
    """Ghi chính sách mới, tăng version. Trả (dữ liệu cũ, bản ghi mới). Người gọi tự ghi audit và commit."""
    pol = get_or_create_policy(db, child_id)
    old = pol.data
    pol.data = new_data          # gán đối tượng mới để SQLAlchemy nhận biết thay đổi JSON
    pol.version += 1
    pol.updated_at = utcnow()
    pol.updated_by = actor_id
    return old, pol
