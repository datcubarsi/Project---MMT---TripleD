"""Router giao diện web (Jinja2 SSR): nối trực tiếp dashboard/templates/ với SQLite và các services sẵn có."""
from __future__ import annotations

import csv
import re
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Depends, Form, HTTPException, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session

from app.api.audit import CHILD_VISIBLE_ACTIONS
from app.config import settings
from app.db import get_db, utcnow
from app.models.audit import AuditLog
from app.models.child import Child, DEFAULT_AGE_GROUP
from app.models.command import ChildRequest, Command
from app.models.device import Device
from app.models.event import Event
from app.models.task import RewardTask
from app.models.user import AuthSession, Role, User
from app.security.deps import client_ip, hash_token, require_csrf, require_role
from app.security.ownership import child_for_reader
from app.services import report as report_svc
from app.services.audit import write_audit
from app.services.policy_service import (
    AGE_GROUP_DEFAULTS,
    AGE_GROUP_POLICY_PRESETS,
    always_allowed_domains,
    defaults_for_age_group,
    effective_data,
    get_or_create_policy,
    policy_field_label,
    verify_and_audit_policy,
)
from app.services.ws_manager import manager, request_heartbeat_sync

router = APIRouter(include_in_schema=False)

_HOST = re.compile(r"^[a-z0-9]([a-z0-9.\-]{0,251}[a-z0-9])?$")

PROJECT_DIR = Path(__file__).resolve().parents[3]
TEMPLATE_DIR = PROJECT_DIR / "dashboard" / "templates"
CATEGORIES_CSV = Path(__file__).resolve().parents[1] / "data" / "categories.csv"

templates = Jinja2Templates(directory=str(TEMPLATE_DIR))

ALL_CATEGORIES = ("education", "entertainment", "social_media", "games", "inappropriate", "uncategorized")

CATEGORY_LABELS: dict[str, str] = {
    "education": "Giáo dục & Học tập",
    "entertainment": "Giải trí",
    "social_media": "Mạng xã hội",
    "games": "Trò chơi (Games)",
    "inappropriate": "Nội dung không phù hợp",
    "uncategorized": "Chưa phân loại",
}

AGE_GROUP_LABELS: dict[str, str] = {
    "6-8": "6 – 8 tuổi",
    "9-11": "9 – 11 tuổi",
    "12-14": "12 – 14 tuổi",
    "15-17": "15 – 17 tuổi",
}

# Lưu tạm self-reflection trong phiên chạy (chưa có bảng DB riêng)
_REFLECTIONS: dict[str, dict[str, str]] = {}


class PolicyView(BaseModel):
    """View-model cho parent/rules.html (hỗ trợ .model_dump(mode='json'))."""

    weekday_limit_min: int
    weekend_limit_min: int
    app_group_limits: dict[str, int | None]
    offline_grace_days: int
    offline_fallback: str
    schedule_matrix: list[list[bool]]
    apps: list[dict[str, Any]]
    category_actions: dict[str, str]
    domain_allowlist: list[str]
    domain_blocklist: list[str]
    safesearch: bool = True
    block_doh: bool = True


class WebChildRequestIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["more_time", "false_block"]
    subject: str | None = Field(None, max_length=253)
    minutes: int | None = Field(None, ge=5, le=120)
    message: str | None = Field(None, max_length=200)


@lru_cache(maxsize=1)
def _domain_category_map() -> dict[str, str]:
    mapping: dict[str, str] = {}
    if not CATEGORIES_CSV.is_file():
        return mapping
    with CATEGORIES_CSV.open("r", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            dom = (row.get("domain") or "").strip().lower()
            cat = (row.get("category") or "uncategorized").strip()
            if dom:
                mapping[dom] = cat
    return mapping


def _categorize_domain(domain: str) -> str:
    dom = (domain or "").strip().lower()
    cmap = _domain_category_map()
    if dom in cmap:
        return cmap[dom]
    parts = dom.split(".")
    for i in range(1, len(parts) - 1):
        parent = ".".join(parts[i:])
        if parent in cmap:
            return cmap[parent]
    return "uncategorized"


def _fmt_sec(sec: int | float | None) -> str:
    s = max(0, int(sec or 0))
    if s < 60:
        return f"{s}s"
    mins = s // 60
    h, r = divmod(mins, 60)
    return f"{h}g {r:02d}p" if h else f"{r}p"


def _fmt_min(mins: int | None) -> str:
    m = max(0, int(mins or 0))
    h, r = divmod(m, 60)
    return f"{h}g {r:02d}p" if h else f"{r}p"


def _fmt_dt(dt: datetime | None) -> str:
    return dt.strftime("%d/%m %H:%M") if dt else "Chưa có"


def _local_now() -> datetime:
    """Giờ địa phương khớp với `adjusted_local_now()` của Agent để đồng bộ ngày thường/cuối tuần."""
    return datetime.now().astimezone()


def _initials(name: str) -> str:
    parts = [w for w in (name or "").strip().split() if w]
    return "".join(w[0].upper() for w in parts[-2:]) or "C"


def _slot_window_str(bits: str) -> str:
    start = bits.find("1")
    end = bits.rfind("1") + 1
    if start < 0:
        return "Khóa cả ngày"
    return f"{start // 2:02d}:{30 if start % 2 else 0:02d}–{end // 2:02d}:{30 if end % 2 else 0:02d}"


def _age_group_preset_views() -> dict[str, dict[str, str]]:
    """Tạo tóm tắt preset web/app/lịch từ AGE_GROUP_POLICY_PRESETS cho trang Hiệp ước."""
    views: dict[str, dict[str, str]] = {}
    for key, p in AGE_GROUP_POLICY_PRESETS.items():
        wd = _slot_window_str(p["schedule"][0])
        we = _slot_window_str(p["schedule"][5])
        cats = [CATEGORY_LABELS.get(c, c) for c in p["blocked_categories"]]
        budgets = [f"{CATEGORY_LABELS.get(k, k)} {v}p" for k, v in p["category_budgets_min"].items()]
        apps = [a["name"] for a in p["apps"]]
        views[key] = {
            "schedule_summary": f"T2–T6: {wd} · T7–CN: {we}",
            "web_blocked_summary": ", ".join(cats) if cats else "Không chặn sẵn",
            "web_budget_summary": ", ".join(budgets) if budgets else "Không giới hạn riêng",
            "apps_summary": ", ".join(apps) if apps else "Không chặn sẵn app",
        }
    return views


def _render(request: Request, name: str, context: dict[str, Any]) -> HTMLResponse:
    ctx = {
        "request": request,
        "fmt_sec": _fmt_sec,
        "category_labels": CATEGORY_LABELS,
        "age_group_labels": AGE_GROUP_LABELS,
        "age_group_defaults": AGE_GROUP_DEFAULTS,
        "age_group_presets": _age_group_preset_views(),
        **context,
    }
    return templates.TemplateResponse(request=request, name=name, context=ctx)


def _get_session_optional(request: Request, db: Session) -> AuthSession | None:
    token = request.cookies.get(settings.session_cookie_name)
    if not token:
        return None
    sess = db.scalar(select(AuthSession).where(AuthSession.token_hash == hash_token(token)))
    if sess is None or sess.expires_at <= utcnow():
        return None
    return sess


def _policy_to_view(raw_data: dict[str, Any]) -> PolicyView:
    eff = effective_data(raw_data)
    blocked_cats = set(eff.get("blocked_categories", []))
    budgets = dict(eff.get("category_budgets_min", {}))
    cat_actions: dict[str, str] = {}
    for cat in ALL_CATEGORIES:
        if cat in blocked_cats:
            cat_actions[cat] = "block"
        elif cat in budgets:
            cat_actions[cat] = "limit"
        else:
            cat_actions[cat] = "allow"

    sched = eff.get("schedule") or ["1" * 48] * 7
    matrix = [[ch == "1" for ch in row] for row in sched]

    app_mode = eff.get("app_mode", "blocklist")
    default_action = "block" if app_mode == "blocklist" else "allow"
    apps = [
        {
            "name": a.get("name", ""),
            "process_name": a.get("name", ""),
            "sha256": a.get("sha256"),
            "category": a.get("category") or "uncategorized",
            "action": a.get("action") or default_action,
        }
        for a in eff.get("apps", [])
    ]

    offline = eff.get("offline") or {}
    return PolicyView(
        weekday_limit_min=int(eff.get("quota_weekday_min", 90)),
        weekend_limit_min=int(eff.get("quota_weekend_min", 180)),
        app_group_limits={
            "games": budgets.get("games"),
            "entertainment": budgets.get("entertainment"),
        },
        offline_grace_days=int(offline.get("max_days", 3)),
        offline_fallback=str(offline.get("mode", "fail_closed")),
        schedule_matrix=matrix,
        apps=apps,
        category_actions=cat_actions,
        domain_allowlist=list(raw_data.get("allowed_domains", [])),
        domain_blocklist=list(raw_data.get("blocked_domains", [])),
        safesearch=True,
        block_doh=True,
    )


def _build_child_vm(
    db: Session,
    child: Child,
    *,
    ip: str = "web-dashboard",
    actor_id: str | None = None,
    source: str = "web.dashboard",
) -> dict[str, Any]:
    pol = get_or_create_policy(db, child.id)
    pol_check = verify_and_audit_policy(db, pol, ip=ip, actor_id=actor_id, source=source)
    pol_vm = _policy_to_view(pol_check.valid_data)
    tamper_alert = pol_check.to_alert_dict()
    if tamper_alert is not None:
        tamper_alert["field_labels"] = [policy_field_label(f) for f in pol_check.changed_fields]
        tamper_alert["child_id"] = child.id
        tamper_alert["child_name"] = child.display_name

    devices_db = db.scalars(
        select(Device).where(Device.child_id == child.id).order_by(Device.enrolled_at)
    ).all()
    devices_vm = []
    used_today_sec = 0
    any_online = False
    any_locked = False
    any_tray_lost = False
    active_count = 0
    for d in devices_db:
        online = manager.is_online(d.id)
        d_tray_vis = bool(getattr(d, "tray_visible", True))
        d_pause_reason = getattr(d, "monitoring_paused_reason", None)
        if d.status == "active":
            active_count += 1
            used_today_sec += int(d.used_today_sec or 0)
            any_online = any_online or online
            any_locked = any_locked or bool(d.locked)
            if not d_tray_vis or d_pause_reason:
                any_tray_lost = True
        devices_vm.append(
            {
                "id": d.id,
                "name": d.name,
                "status": d.status,
                "online": online,
                "locked": bool(d.locked),
                "tray_visible": d_tray_vis,
                "monitoring_paused_reason": d_pause_reason,
                "used_today_sec": int(d.used_today_sec or 0),
                "used_today_str": _fmt_sec(d.used_today_sec),
                "last_seen_str": _fmt_dt(d.last_seen_at),
                "last_policy_version": int(d.last_policy_version or 0),
                "clock_skew_sec": int(d.clock_skew_sec or 0),
                "enrolled_str": _fmt_dt(d.enrolled_at),
            }
        )

    reqs_db = db.scalars(
        select(ChildRequest)
        .where(ChildRequest.child_id == child.id)
        .order_by(desc(ChildRequest.created_at))
        .limit(50)
    ).all()
    reqs_vm = [
        {
            "id": r.id,
            "child_id": child.id,
            "child_name": child.display_name,
            "child_initials": _initials(child.display_name),
            "type": r.type,
            "subject": r.subject,
            "minutes": r.minutes,
            "message": r.message,
            "status": r.status,
            "decision_note": r.decision_note,
            "created_at_str": _fmt_dt(r.created_at),
            "decided_at_str": _fmt_dt(r.decided_at) if r.decided_at else None,
            "sort_ts": (r.decided_at or r.created_at).isoformat(),
        }
        for r in reqs_db
    ]
    pending_count = sum(1 for r in reqs_vm if r["status"] == "pending")

    tasks_db = db.scalars(
        select(RewardTask)
        .where(RewardTask.child_id == child.id)
        .order_by(desc(RewardTask.created_at))
        .limit(50)
    ).all()
    tasks_vm = [
        {
            "id": t.id,
            "child_id": child.id,
            "title": t.title,
            "reward_minutes": int(t.reward_minutes or 0),
            "status": t.status,
            "child_note": t.child_note,
            "created_at_str": _fmt_dt(t.created_at),
            "completed_at_str": _fmt_dt(t.completed_at) if t.completed_at else None,
            "decided_at_str": _fmt_dt(t.decided_at) if t.decided_at else None,
            "sort_ts": (t.decided_at or t.completed_at or t.created_at).isoformat(),
        }
        for t in tasks_db
    ]
    pending_tasks_count = sum(1 for t in tasks_vm if t["status"] == "completed_pending")
    unread_tasks_count = sum(1 for t in tasks_vm if t["status"] in ("assigned", "rejected"))
    inbox_items = sorted(
        [
            {"inbox_kind": "parent_task", **t}
            for t in tasks_vm
        ]
        + [
            {"inbox_kind": "child_request", **r}
            for r in reqs_vm
        ],
        key=lambda item: item["sort_ts"],
        reverse=True,
    )
    local_now = _local_now()
    local_midnight_utc = (
        datetime.combine(local_now.date(), datetime.min.time(), tzinfo=local_now.tzinfo)
        .astimezone(timezone.utc)
        .replace(tzinfo=None)
    )
    task_bonus_min = sum(
        int(t.reward_minutes or 0)
        for t in tasks_db
        if t.status == "rewarded" and t.decided_at is not None and t.decided_at >= local_midnight_utc
    )
    active_ids = [d.id for d in devices_db if d.status == "active"]
    max_dev_add_min = 0
    if active_ids:
        add_cmds = db.scalars(
            select(Command).where(
                Command.device_id.in_(active_ids),
                Command.type == "add_time",
                Command.created_at >= local_midnight_utc,
            )
        ).all()
        per_dev: dict[str, int] = {}
        for cmd in add_cmds:
            mins = int((cmd.payload or {}).get("minutes") or 0)
            if mins > 0:
                per_dev[cmd.device_id] = per_dev.get(cmd.device_id, 0) + mins
        max_dev_add_min = max(per_dev.values(), default=0)
    bonus_min = max(task_bonus_min, max_dev_add_min)

    age_group = child.age_group if child.age_group in AGE_GROUP_LABELS else DEFAULT_AGE_GROUP
    base_limit_min = pol_vm.weekend_limit_min if local_now.weekday() >= 5 else pol_vm.weekday_limit_min
    daily_limit_min = base_limit_min + bonus_min
    paused_until_dt = child.paused_until if child.paused_until and child.paused_until > utcnow() else None
    paused_until_str = (
        paused_until_dt.replace(tzinfo=timezone.utc).astimezone().strftime("%H:%M %d/%m")
        if paused_until_dt is not None
        else None
    )

    return {
        "id": child.id,
        "name": child.display_name,
        "initials": _initials(child.display_name),
        "age_group": age_group,
        "age_label": AGE_GROUP_LABELS[age_group],
        "active_device_count": active_count,
        "online": any_online,
        "locked": any_locked,
        "any_tray_lost": any_tray_lost,
        "paused": paused_until_dt is not None,
        "paused_until": paused_until_str,
        "bonus_min": bonus_min,
        "used_today_sec": used_today_sec,
        "used_today_str": _fmt_sec(used_today_sec),
        "base_limit_min": base_limit_min,
        "base_limit_str": _fmt_min(base_limit_min),
        "daily_limit_min": daily_limit_min,
        "daily_limit_str": _fmt_min(daily_limit_min),
        "policy_version": pol_check.valid_version,
        "policy_tampered": pol_check.tampered,
        "policy_tamper_alert": tamper_alert,
        "policy": pol_vm,
        "devices": devices_vm,
        "requests": reqs_vm,
        "pending_count": pending_count,
        "tasks": tasks_vm,
        "pending_tasks_count": pending_tasks_count,
        "unread_tasks_count": unread_tasks_count,
        "inbox_items": inbox_items,
        "reflection": _REFLECTIONS.get(child.id),
        "category_split": [],
    }


def _build_report_vm(db: Session, child: Child) -> dict[str, Any]:
    end = utcnow().date()
    start, end = report_svc.date_range("week", end)
    summary = report_svc.build_summary(db, child, start, end)

    lo = datetime.combine(start, datetime.min.time())
    hi = datetime.combine(end + timedelta(days=1), datetime.min.time())
    in_range = (Event.child_id == child.id, Event.ts >= lo, Event.ts < hi)

    day_col = func.date(Event.ts)
    blocked_per_day = {
        str(d): int(c)
        for d, c in db.execute(
            select(day_col, func.count(Event.id))
            .where(*in_range, Event.type.in_(report_svc.BLOCK_TYPES))
            .group_by(day_col)
        )
    }
    total_events = int(db.scalar(select(func.count(Event.id)).where(*in_range)) or 0)

    daily_series = [
        {
            "date": d["date"],
            "total_sec": d["seconds"],
            "blocked_count": blocked_per_day.get(d["date"], 0),
        }
        for d in summary["daily"]
    ]
    today_sec = daily_series[-1]["total_sec"] if daily_series else 0
    total_sec = sum(d["total_sec"] for d in daily_series)

    top_apps = [
        {"subject": a["name"], "duration_sec": a["seconds"]}
        for a in summary["top_apps"]
    ]

    cat_counts: dict[str, int] = {}
    top_domains = []
    for d in summary["top_domains"]:
        cat = _categorize_domain(d["name"])
        top_domains.append({"subject": d["name"], "count": d["queries"], "category": cat})
        cat_counts[cat] = cat_counts.get(cat, 0) + d["queries"]

    total_q = sum(cat_counts.values()) or 1
    category_breakdown = [
        {
            "category": cat,
            "count": cnt,
            "pct": round((cnt / total_q) * 100),
        }
        for cat, cnt in sorted(cat_counts.items(), key=lambda x: -x[1])
    ]

    return {
        "start_date": summary["range"]["start"],
        "end_date": summary["range"]["end"],
        "today_duration_sec": today_sec,
        "total_duration_sec": total_sec,
        "total_blocked": summary["blocks"]["total"],
        "blocked_app_count": summary["blocks"]["apps"],
        "blocked_domain_count": summary["blocks"]["domains"],
        "total_events": total_events,
        "daily_series": daily_series,
        "top_apps": top_apps,
        "top_domains": top_domains,
        "category_breakdown": category_breakdown,
    }


def _fmt_domain_sample(items: list[str], limit: int = 3) -> str:
    if len(items) <= limit:
        return ", ".join(items)
    return f"{', '.join(items[:limit])} (+{len(items) - limit} trang khác)"


def _summarize_policy_diff(old: dict[str, Any] | None, new: dict[str, Any] | None) -> str:
    old_d = old if isinstance(old, dict) else {}
    new_d = new if isinstance(new, dict) else {}
    if not old_d and set(new_d.keys()) <= {"version"}:
        ver = new_d.get("version")
        return f"Áp dụng bộ quy tắc mới (phiên bản v{ver})" if ver else "Áp dụng bộ quy tắc mới"

    changes: list[str] = []
    if old_d.get("quota_weekday_min") != new_d.get("quota_weekday_min") and new_d.get("quota_weekday_min") is not None:
        if old_d.get("quota_weekday_min") is not None:
            changes.append(
                f"Giờ ngày thường: {_fmt_min(old_d['quota_weekday_min'])} → {_fmt_min(new_d['quota_weekday_min'])}"
            )
        else:
            changes.append(f"Giờ ngày thường: {_fmt_min(new_d['quota_weekday_min'])}")

    if old_d.get("quota_weekend_min") != new_d.get("quota_weekend_min") and new_d.get("quota_weekend_min") is not None:
        if old_d.get("quota_weekend_min") is not None:
            changes.append(
                f"Giờ cuối tuần: {_fmt_min(old_d['quota_weekend_min'])} → {_fmt_min(new_d['quota_weekend_min'])}"
            )
        else:
            changes.append(f"Giờ cuối tuần: {_fmt_min(new_d['quota_weekend_min'])}")

    old_bc = set(old_d.get("blocked_categories") or [])
    new_bc = set(new_d.get("blocked_categories") or [])
    added_bc = sorted(new_bc - old_bc)
    removed_bc = sorted(old_bc - new_bc)
    if added_bc:
        changes.append("Chặn thêm nhóm: " + ", ".join(CATEGORY_LABELS.get(c, c) for c in added_bc))
    if removed_bc:
        changes.append("Bỏ chặn nhóm: " + ", ".join(CATEGORY_LABELS.get(c, c) for c in removed_bc))

    old_bd = set(old_d.get("blocked_domains") or [])
    new_bd = set(new_d.get("blocked_domains") or [])
    added_bd = sorted(new_bd - old_bd)
    removed_bd = sorted(old_bd - new_bd)
    if added_bd:
        changes.append(f"Chặn thêm trang: {_fmt_domain_sample(added_bd)}")
    if removed_bd:
        changes.append(f"Bỏ chặn trang: {_fmt_domain_sample(removed_bd)}")

    old_ad = set(old_d.get("allowed_domains") or [])
    new_ad = set(new_d.get("allowed_domains") or [])
    added_ad = sorted(new_ad - old_ad)
    removed_ad = sorted(old_ad - new_ad)
    if added_ad:
        changes.append(f"Cho phép thêm trang: {_fmt_domain_sample(added_ad)}")
    if removed_ad:
        changes.append(f"Bỏ cho phép trang: {_fmt_domain_sample(removed_ad)}")

    if old_d.get("category_budgets_min") != new_d.get("category_budgets_min"):
        changes.append("Điều chỉnh giới hạn giờ theo nhóm web")
    if old_d.get("schedule") != new_d.get("schedule"):
        changes.append("Thay đổi khung giờ được phép trong tuần")
    if old_d.get("apps") != new_d.get("apps") or old_d.get("app_mode") != new_d.get("app_mode"):
        changes.append("Cập nhật quy tắc ứng dụng")
    if old_d.get("offline") != new_d.get("offline"):
        changes.append("Cập nhật quy tắc khi mất mạng")

    if changes:
        return " · ".join(changes)
    if new_d.get("version"):
        return f"Áp dụng bộ quy tắc (phiên bản v{new_d['version']})"
    return "Đã lưu thay đổi quy tắc sử dụng"


def _format_audit_entry(
    row: AuditLog,
    *,
    is_parent: bool,
    child_name: str,
    users_map: dict[str, User],
    device_names: dict[str, str],
    req_map: dict[str, ChildRequest],
) -> dict[str, Any]:
    new = row.new_value if isinstance(row.new_value, dict) else {}
    old = row.old_value if isinstance(row.old_value, dict) else {}
    req_id = str(new.get("request_id") or "")
    linked_req = req_map.get(req_id)

    action = row.action
    action_label = "Hoạt động hệ thống"
    badge_class = "tinted-slate"
    detail = "Đã ghi nhận thay đổi trong hệ thống"

    if action == "request.decided":
        decision = new.get("decision")
        rtype = new.get("type") or (linked_req.type if linked_req else "")
        subj = new.get("subject") or new.get("allowed_domain") or (linked_req.subject if linked_req else None)
        mins = new.get("minutes") or (linked_req.minutes if linked_req else None)
        pushed = new.get("pushed")
        if decision == "approve":
            action_label = "Đã duyệt yêu cầu"
            badge_class = "tinted-emerald"
            if rtype == "more_time":
                detail = f"Đồng ý cho con thêm {mins} phút sử dụng" if mins else "Đồng ý yêu cầu xin thêm thời gian"
                if pushed is True:
                    detail += " (đã gửi xuống máy)"
                elif pushed is False:
                    detail += " (chờ máy kết nối mạng)"
            else:
                detail = f"Đồng ý mở chặn trang web {subj}" if subj else "Đồng ý mở chặn trang web bị chặn nhầm"
        else:
            action_label = "Chưa duyệt yêu cầu"
            badge_class = "tinted-rose"
            if rtype == "more_time":
                detail = f"Chưa đồng ý yêu cầu xin thêm {mins} phút" if mins else "Chưa đồng ý yêu cầu xin thêm thời gian"
            else:
                detail = f"Chưa đồng ý mở chặn trang web {subj}" if subj else "Chưa đồng ý yêu cầu mở chặn trang web"

    elif action == "request.create":
        action_label = "Gửi yêu cầu"
        badge_class = "tinted-indigo"
        rtype = new.get("type") or (linked_req.type if linked_req else "")
        subj = new.get("subject") or (linked_req.subject if linked_req else None)
        mins = new.get("minutes") or (linked_req.minutes if linked_req else None)
        if rtype == "more_time":
            detail = f"Xin thêm {mins} phút sử dụng máy" if mins else "Xin thêm thời gian sử dụng máy"
        else:
            detail = f"Báo trang web {subj} bị chặn nhầm" if subj else "Báo trang web bị chặn nhầm"

    elif action == "command.create":
        ctype = new.get("type")
        dev_name = device_names.get(str(new.get("device_id") or "")) or "thiết bị của con"
        if ctype == "lock":
            action_label = "Tạm khóa máy"
            badge_class = "tinted-rose"
            detail = f"Gửi lệnh tạm khóa máy {dev_name}"
        elif ctype == "unlock":
            action_label = "Mở khóa máy"
            badge_class = "tinted-emerald"
            detail = f"Gửi lệnh mở khóa máy {dev_name}"
        elif ctype == "add_time":
            mins = new.get("minutes")
            action_label = "Cộng thêm giờ"
            badge_class = "tinted-indigo"
            detail = f"Cộng thêm {mins} phút sử dụng cho máy {dev_name}" if mins else f"Cộng thêm giờ cho máy {dev_name}"
        else:
            action_label = "Điều khiển máy"
            badge_class = "tinted-amber"
            detail = f"Gửi lệnh điều khiển tới máy {dev_name}"

    elif action == "device.enroll":
        action_label = "Kết nối thiết bị"
        badge_class = "tinted-emerald"
        dev_name = new.get("device_name") or device_names.get(str(new.get("device_id") or "")) or "thiết bị mới"
        detail = f"Đã kết nối thiết bị mới: {dev_name}"

    elif action == "device.revoke":
        action_label = "Gỡ thiết bị"
        badge_class = "tinted-rose"
        dev_name = new.get("device_name") or device_names.get(str(new.get("device_id") or "")) or "thiết bị cũ"
        detail = f"Đã gỡ kết nối thiết bị: {dev_name}"

    elif action == "device.clock_tamper":
        action_label = "Cảnh báo chỉnh đồng hồ"
        badge_class = "tinted-rose"
        dev_name = new.get("device_name") or device_names.get(str(new.get("device_id") or "")) or "thiết bị của con"
        skew_val = int(new.get("clock_skew_sec") or 0)
        mins_off = max(1, round(abs(skew_val) / 60))
        dir_txt = "lùi" if skew_val < 0 else "tăng"
        detail = f"Phát hiện đồng hồ máy {dev_name} bị {dir_txt} khoảng {mins_off} phút so với máy chủ (hạn mức không thay đổi)"

    elif action == "policy.update":
        action_label = "Cập nhật quy tắc"
        badge_class = "tinted-amber"
        detail = _summarize_policy_diff(old, new)

    elif action == "policy.tamper_detected":
        action_label = "Cảnh báo sửa policy trái phép"
        badge_class = "tinted-rose"
        labels = new.get("changed_field_labels") or [
            policy_field_label(str(f)) for f in (new.get("changed_fields") or [])
        ]
        labels_txt = ", ".join(labels) if labels else "chữ ký HMAC"
        v_valid = old.get("version")
        v_bad = new.get("version")
        ver_note = f" (v{v_valid} → v{v_bad})" if (v_valid is not None and v_bad is not None and v_valid != v_bad) else ""
        tampered_data = new.get("tampered_data") if isinstance(new.get("tampered_data"), dict) else {}
        diff_summary = _summarize_policy_diff(old, tampered_data) if tampered_data else ""
        detail = f"Phát hiện chữ ký HMAC không hợp lệ tại: {labels_txt}{ver_note}."
        if diff_summary and diff_summary != "Đã lưu thay đổi quy tắc sử dụng":
            detail += f" Nội dung bị sửa: {diff_summary}."
        detail += " Hệ thống đã từ chối áp dụng và giữ nguyên chính sách hợp lệ gần nhất."

    elif action == "report.export":
        action_label = "Xuất báo cáo"
        badge_class = "tinted-slate"
        fmt = str(new.get("format") or "").upper()
        detail = f"Đã tải báo cáo hoạt động (tệp {fmt})" if fmt else "Đã tải báo cáo hoạt động"

    elif action == "task.create":
        action_label = "Giao nhiệm vụ"
        badge_class = "tinted-indigo"
        title = new.get("title") or "nhiệm vụ mới"
        mins = new.get("reward_minutes")
        detail = f'Giao nhiệm vụ "{title}" (thưởng +{mins} phút)' if mins else f'Giao nhiệm vụ "{title}"'

    elif action == "task.complete":
        action_label = "Hoàn thành nhiệm vụ"
        badge_class = "tinted-amber"
        title = new.get("title") or "nhiệm vụ"
        note = new.get("child_note")
        detail = f'Báo hoàn thành nhiệm vụ "{title}"'
        if note:
            detail += f' — "{note}"'

    elif action == "task.decided":
        decision = new.get("decision")
        title = new.get("title") or "nhiệm vụ"
        mins = new.get("reward_minutes")
        pushed = new.get("pushed")
        if decision == "approved":
            action_label = "Thưởng nhiệm vụ"
            badge_class = "tinted-emerald"
            detail = f'Xác nhận hoàn thành "{title}" và thưởng +{mins} phút' if mins else f'Xác nhận hoàn thành "{title}"'
            if pushed is True:
                detail += " (đã gửi xuống máy)"
            elif pushed is False:
                detail += " (chờ máy kết nối mạng)"
        else:
            action_label = "Làm lại nhiệm vụ"
            badge_class = "tinted-rose"
            detail = f'Chưa đạt nhiệm vụ "{title}", gửi lại để con hoàn thiện'

    elif action == "task.delete":
        action_label = "Xóa nhiệm vụ"
        badge_class = "tinted-slate"
        title = old.get("title") or "nhiệm vụ"
        detail = f'Đã xóa nhiệm vụ "{title}"'

    elif action == "data.delete_all":
        action_label = "Xóa dữ liệu"
        badge_class = "tinted-rose"
        detail = "Đã xóa toàn bộ lịch sử hoạt động cũ của con"

    elif action == "policy.pause":
        hrs = int(new.get("hours") or 0)
        if hrs > 0:
            action_label = "Tạm nghỉ kiểm soát"
            badge_class = "tinted-emerald"
            detail = f"Bật chế độ tạm dừng toàn bộ kiểm soát trong {hrs} giờ"
        else:
            action_label = "Bật lại kiểm soát"
            badge_class = "tinted-indigo"
            detail = "Đã tắt chế độ tạm nghỉ, áp dụng lại quy tắc bảo vệ"

    elif action == "device.uninstall":
        action_label = "Gỡ cài đặt Agent"
        badge_class = "tinted-slate"
        dev_name = new.get("device_name") or device_names.get(str(new.get("device_id") or "")) or "thiết bị"
        detail = f"Phụ huynh xác nhận mật khẩu gỡ cài đặt hợp lệ trên {dev_name}"

    elif action == "device.uninstall_failed":
        action_label = "Thử gỡ Agent không hợp lệ"
        badge_class = "tinted-rose"
        dev_name = new.get("device_name") or device_names.get(str(new.get("device_id") or "")) or "thiết bị"
        detail = f"Phát hiện nhập sai email hoặc mật khẩu phụ huynh khi gỡ cài đặt trên {dev_name}"

    elif action == "device.tray_lost":
        action_label = "Mất biểu tượng Tray (tạm dừng giám sát)"
        badge_class = "tinted-rose"
        dev_name = new.get("device_name") or device_names.get(str(new.get("device_id") or "")) or "thiết bị"
        reason_code = new.get("reason") or "tray_lost"
        detail = f"Tạm dừng giám sát trên {dev_name} vì mất icon hoặc tín hiệu Tray UI ({reason_code}), không chạy ẩn"

    elif action == "device.tray_restored":
        action_label = "Khôi phục Tray & tiếp tục giám sát"
        badge_class = "tinted-emerald"
        dev_name = new.get("device_name") or device_names.get(str(new.get("device_id") or "")) or "thiết bị"
        detail = f"Biểu tượng Tray đã hiển thị trở lại trên {dev_name}, tiếp tục thực thi chính sách"

    elif action == "child.update":
        action_label = "Đổi nhóm tuổi"
        badge_class = "tinted-indigo"
        detail = f"Chuyển nhóm tuổi từ {old.get('age_group', '?')} sang {new.get('age_group', '?')}"

    actor_user = users_map.get(row.actor_id) if row.actor_id else None
    if is_parent:
        if action in ("request.create", "task.complete"):
            if actor_user is None:
                actor_label = f"{child_name} (trên máy tính)"
            elif actor_user.role == Role.child_view.value:
                actor_label = f"{child_name} (trên web)"
            else:
                actor_label = f"{actor_user.full_name} (xem góc con)"
        elif actor_user is not None:
            actor_label = actor_user.full_name or "Phụ huynh"
        elif action == "policy.tamper_detected":
            actor_label = "Không xác định (sửa DB trái phép)"
        else:
            actor_label = "Hệ thống"

        raw_ip = (row.ip or "").strip()
        if raw_ip in ("127.0.0.1", "::1", "localhost"):
            ip_label = f"Máy nội bộ ({raw_ip})"
        elif raw_ip and raw_ip != "unknown":
            ip_label = raw_ip
        else:
            ip_label = "Không rõ"
    else:
        if action == "policy.tamper_detected":
            actor_label = "Hệ thống phát hiện"
        else:
            actor_label = "Em" if action in ("request.create", "task.complete") else "Bố/Mẹ"
        ip_label = ""

    return {
        "id": row.id,
        "ts_str": row.ts.strftime("%d/%m/%Y %H:%M"),
        "action": row.action,
        "action_label": action_label,
        "badge_class": badge_class,
        "actor_label": actor_label,
        "ip_label": ip_label,
        "detail_text": detail,
        "ip": row.ip if is_parent else "",
        "actor_id": (row.actor_id or "system") if is_parent else "",
        "old_value": row.old_value,
        "new_value": row.new_value,
    }


def _build_audit_vm(db: Session, child_id: str, is_parent: bool) -> list[dict[str, Any]]:
    q = (
        select(AuditLog)
        .where(AuditLog.target == f"child:{child_id}", AuditLog.action.in_(CHILD_VISIBLE_ACTIONS))
        .order_by(desc(AuditLog.id))
        .limit(50)
    )
    rows = db.scalars(q).all()
    if not rows:
        return []

    child = db.get(Child, child_id)
    child_name = child.display_name if child is not None else "Con"

    device_names = {
        d.id: d.name
        for d in db.scalars(select(Device).where(Device.child_id == child_id)).all()
    }

    actor_ids = {r.actor_id for r in rows if r.actor_id}
    users_map = (
        {u.id: u for u in db.scalars(select(User).where(User.id.in_(actor_ids))).all()}
        if actor_ids
        else {}
    )

    req_ids = {
        str(r.new_value.get("request_id"))
        for r in rows
        if isinstance(r.new_value, dict) and r.new_value.get("request_id")
    }
    req_map = (
        {req.id: req for req in db.scalars(select(ChildRequest).where(ChildRequest.id.in_(req_ids))).all()}
        if req_ids
        else {}
    )

    return [
        _format_audit_entry(
            r,
            is_parent=is_parent,
            child_name=child_name,
            users_map=users_map,
            device_names=device_names,
            req_map=req_map,
        )
        for r in rows
    ]


def _user_vm(user: User) -> dict[str, Any]:
    return {
        "id": user.id,
        "email": user.email,
        "full_name": user.full_name,
        "role": user.role,
        "totp_enabled": bool(getattr(user, "totp_enabled", False)),
    }


def _parent_base_context(
    db: Session,
    sess: AuthSession,
    active_tab: str,
    child_id: str | None,
    fallback_first: bool,
    *,
    request: Request | None = None,
) -> tuple[dict[str, Any], Child | None]:
    user = sess.user
    req_ip = client_ip(request) if request is not None else "web-parent"
    children_db = db.scalars(
        select(Child).where(Child.parent_id == user.id).order_by(Child.created_at)
    ).all()
    children_vm = [
        _build_child_vm(db, c, ip=req_ip, actor_id=user.id, source=f"web.parent.{active_tab}")
        for c in children_db
    ]
    db.commit()  # lưu policy mặc định hoặc audit tamper nếu vừa phát hiện

    pending_requests = [
        r for c in children_vm for r in c["requests"] if r["status"] == "pending"
    ]
    selected_vm = None
    selected_db = None
    if child_id:
        for vm, raw in zip(children_vm, children_db):
            if vm["id"] == child_id:
                selected_vm, selected_db = vm, raw
                break
    if selected_vm is None and fallback_first and children_vm:
        selected_vm, selected_db = children_vm[0], children_db[0]

    policy_tamper_alerts = [
        c["policy_tamper_alert"]
        for c in children_vm
        if c.get("policy_tampered") and c.get("policy_tamper_alert")
    ]
    active_tamper_alert = (
        selected_vm["policy_tamper_alert"]
        if (selected_vm is not None and selected_vm.get("policy_tampered"))
        else (policy_tamper_alerts[0] if policy_tamper_alerts else None)
    )

    ctx = {
        "user": _user_vm(user),
        "csrf_token": sess.csrf_token,
        "active_tab": active_tab,
        "family": {
            "parent_name": user.full_name,
            "email": user.email,
            "children": children_vm,
        },
        "selected_child": selected_vm,
        "pending_requests": pending_requests,
        "total_pending_requests": len(pending_requests),
        "child_unread_count": 0,
        "policy_tamper_alerts": policy_tamper_alerts,
        "active_tamper_alert": active_tamper_alert,
    }
    return ctx, selected_db


def _child_base_context(
    db: Session,
    sess: AuthSession,
    active_tab: str,
    child_id: str | None,
    *,
    request: Request | None = None,
) -> tuple[dict[str, Any], Child | None]:
    user = sess.user
    req_ip = client_ip(request) if request is not None else "web-child"
    if user.role == Role.parent.value:
        children_db = db.scalars(
            select(Child).where(Child.parent_id == user.id).order_by(Child.created_at)
        ).all()
        children_vm = [
            _build_child_vm(db, c, ip=req_ip, actor_id=user.id, source=f"web.child.{active_tab}")
            for c in children_db
        ]
        db.commit()
        target_vm, target_db = None, None
        if child_id:
            for vm, raw in zip(children_vm, children_db):
                if vm["id"] == child_id:
                    target_vm, target_db = vm, raw
                    break
        if target_vm is None and children_vm:
            target_vm, target_db = children_vm[0], children_db[0]
        family = {"parent_name": user.full_name, "email": user.email, "children": children_vm}
    else:
        target_db = db.get(Child, user.child_id) if user.child_id else None
        target_vm = (
            _build_child_vm(db, target_db, ip=req_ip, actor_id=user.id, source=f"web.child.{active_tab}")
            if target_db
            else None
        )
        db.commit()
        family = {
            "parent_name": user.full_name,
            "email": user.email,
            "children": [target_vm] if target_vm else [],
        }

    active_tamper_alert = (
        target_vm["policy_tamper_alert"]
        if (target_vm is not None and target_vm.get("policy_tampered"))
        else None
    )
    policy_tamper_alerts = [active_tamper_alert] if active_tamper_alert else []

    ctx = {
        "user": _user_vm(user),
        "csrf_token": sess.csrf_token,
        "active_tab": active_tab,
        "family": family,
        "current_child": target_vm,
        "total_pending_requests": 0,
        "child_unread_count": int(target_vm["unread_tasks_count"]) if target_vm else 0,
        "policy_tamper_alerts": policy_tamper_alerts,
        "active_tamper_alert": active_tamper_alert,
    }
    return ctx, target_db


# ==================== AUTH PAGES ====================

@router.get("/", response_class=HTMLResponse)
def root_page(request: Request, db: Session = Depends(get_db)):
    sess = _get_session_optional(request, db)
    if sess is not None:
        dest = "/child/focus" if sess.user.role == Role.child_view.value else "/parent/overview"
        return RedirectResponse(dest, status_code=303)
    return RedirectResponse("/login", status_code=303)


@router.get("/login", response_class=HTMLResponse)
def login_page(request: Request, db: Session = Depends(get_db)):
    sess = _get_session_optional(request, db)
    if sess is not None:
        dest = "/child/focus" if sess.user.role == Role.child_view.value else "/parent/overview"
        return RedirectResponse(dest, status_code=303)
    return _render(
        request,
        "auth/login.html",
        {"csrf_token": "", "min_password_length": settings.min_password_length},
    )


# ==================== PARENT PAGES ====================

@router.get("/parent/overview", response_class=HTMLResponse)
def parent_overview(request: Request, child_id: str | None = None, db: Session = Depends(get_db)):
    sess = _get_session_optional(request, db)
    if sess is None or sess.user.role != Role.parent.value:
        return RedirectResponse("/login", status_code=303)
    if child_id:
        child = db.get(Child, child_id)
        if child is not None and child.parent_id == sess.user.id:
            dev_ids = list(
                db.scalars(
                    select(Device.id).where(Device.child_id == child.id, Device.status == "active")
                ).all()
            )
            if dev_ids and request_heartbeat_sync(dev_ids, timeout_sec=1.0) > 0:
                db.expire_all()
    ctx, _ = _parent_base_context(db, sess, "overview", child_id, fallback_first=False, request=request)
    return _render(request, "parent/overview.html", ctx)


@router.get("/parent/rules", response_class=HTMLResponse)
def parent_rules(request: Request, child_id: str | None = None, db: Session = Depends(get_db)):
    sess = _get_session_optional(request, db)
    if sess is None or sess.user.role != Role.parent.value:
        return RedirectResponse("/login", status_code=303)
    ctx, _ = _parent_base_context(db, sess, "rules", child_id, fallback_first=True, request=request)
    return _render(request, "parent/rules.html", ctx)


@router.get("/parent/reports", response_class=HTMLResponse)
def parent_reports(request: Request, child_id: str | None = None, db: Session = Depends(get_db)):
    sess = _get_session_optional(request, db)
    if sess is None or sess.user.role != Role.parent.value:
        return RedirectResponse("/login", status_code=303)
    ctx, selected_db = _parent_base_context(db, sess, "reports", child_id, fallback_first=True, request=request)
    ctx["report"] = _build_report_vm(db, selected_db) if selected_db else None
    ctx["audit_items"] = _build_audit_vm(db, selected_db.id, is_parent=True) if selected_db else []
    return _render(request, "parent/reports.html", ctx)


@router.get("/parent/pact", response_class=HTMLResponse)
def parent_pact(request: Request, child_id: str | None = None, db: Session = Depends(get_db)):
    sess = _get_session_optional(request, db)
    if sess is None or sess.user.role != Role.parent.value:
        return RedirectResponse("/login", status_code=303)
    ctx, selected_db = _parent_base_context(db, sess, "pact", child_id, fallback_first=True, request=request)
    viewer_accounts = []
    if selected_db is not None:
        viewers = db.scalars(
            select(User).where(User.child_id == selected_db.id, User.role == Role.child_view.value)
        ).all()
        viewer_accounts = [{"email": v.email, "role": v.role} for v in viewers]
    ctx["viewer_accounts"] = viewer_accounts
    ctx["nt6_domains"] = list(always_allowed_domains())
    return _render(request, "parent/pact.html", ctx)


# ==================== CHILD PAGES ====================

@router.get("/child/focus", response_class=HTMLResponse)
def child_focus(request: Request, child_id: str | None = None, db: Session = Depends(get_db)):
    sess = _get_session_optional(request, db)
    if sess is None:
        return RedirectResponse("/login", status_code=303)
    ctx, target_db = _child_base_context(db, sess, "focus", child_id, request=request)
    ctx["report"] = _build_report_vm(db, target_db) if target_db else None
    return _render(request, "child/focus.html", ctx)


@router.get("/child/requests", response_class=HTMLResponse)
def child_requests_page(request: Request, child_id: str | None = None, db: Session = Depends(get_db)):
    sess = _get_session_optional(request, db)
    if sess is None:
        return RedirectResponse("/login", status_code=303)
    ctx, _ = _child_base_context(db, sess, "requests", child_id, request=request)
    return _render(request, "child/requests.html", ctx)


_DAY_NAMES = ("Thứ Hai", "Thứ Ba", "Thứ Tư", "Thứ Năm", "Thứ Sáu", "Thứ Bảy", "Chủ Nhật")


def _format_schedule_row(row: str) -> str:
    if len(row) != 48:
        return "Không xác định"
    ranges: list[str] = []
    start: int | None = None
    for i, ch in enumerate(row):
        if ch == "1" and start is None:
            start = i
        elif ch != "1" and start is not None:
            ranges.append(f"{start // 2:02d}:{(start % 2) * 30:02d}–{i // 2:02d}:{(i % 2) * 30:02d}")
            start = None
    if start is not None:
        ranges.append(f"{start // 2:02d}:{(start % 2) * 30:02d}–24:00")
    return ", ".join(ranges) if ranges else "Không có khung giờ mở"


@router.get("/child/transparency", response_class=HTMLResponse)
def child_transparency(request: Request, child_id: str | None = None, db: Session = Depends(get_db)):
    sess = _get_session_optional(request, db)
    if sess is None:
        return RedirectResponse("/login", status_code=303)
    ctx, target_db = _child_base_context(db, sess, "transparency", child_id, request=request)
    ctx["nt6_domains"] = list(always_allowed_domains())
    ctx["audit_items"] = _build_audit_vm(db, target_db.id, is_parent=False) if target_db else []

    schedule_rows: list[dict[str, str]] = []
    rules_summary: dict[str, Any] | None = None
    recent_blocks: list[dict[str, str]] = []

    if target_db is not None:
        pol = get_or_create_policy(db, target_db.id)
        check = verify_and_audit_policy(
            db, pol, ip=client_ip(request), actor_id=sess.user.id, source="web.child.transparency"
        )
        db.commit()
        eff = effective_data(check.valid_data)
        sched = eff.get("schedule") or ["1" * 48] * 7
        for idx, day_name in enumerate(_DAY_NAMES):
            row_str = sched[idx] if idx < len(sched) else ""
            schedule_rows.append({"day": day_name, "hours": _format_schedule_row(row_str)})

        blocked_cats = [CATEGORY_LABELS.get(c, c) for c in (eff.get("blocked_categories") or [])]
        blocked_doms = list(eff.get("blocked_domains") or [])
        allowed_doms = list(eff.get("allowed_domains") or [])
        app_mode = str(eff.get("app_mode", "blocklist"))
        app_names = [str(a.get("name", "")) for a in (eff.get("apps") or []) if a.get("name")]
        offline = eff.get("offline") or {}

        rules_summary = {
            "version": check.valid_version,
            "weekday_str": _fmt_min(int(eff.get("quota_weekday_min", 90))),
            "weekend_str": _fmt_min(int(eff.get("quota_weekend_min", 180))),
            "blocked_categories": blocked_cats,
            "blocked_domains": blocked_doms,
            "allowed_domains": allowed_doms,
            "app_mode": app_mode,
            "app_names": app_names,
            "offline_mode": str(offline.get("mode", "fail_closed")),
            "offline_max_days": int(offline.get("max_days", 3)),
        }

        blk_events = db.scalars(
            select(Event)
            .where(Event.child_id == target_db.id, Event.type.in_(report_svc.BLOCK_TYPES))
            .order_by(desc(Event.ts))
            .limit(15)
        ).all()
        for ev in blk_events:
            kind = "domain" if ev.type == "blocked_domain" else "app"
            recent_blocks.append(
                {
                    "ts_str": _fmt_dt(ev.ts),
                    "kind": kind,
                    "kind_label": "Web" if kind == "domain" else "App",
                    "subject": ev.subject or "",
                    "reason": "Trang web thuộc quy tắc chặn" if kind == "domain" else "Ứng dụng thuộc quy tắc chặn",
                }
            )

    ctx["schedule_rows"] = schedule_rows
    ctx["rules_summary"] = rules_summary
    ctx["recent_blocks"] = recent_blocks
    return _render(request, "child/transparency.html", ctx)


@router.get("/child/journal", response_class=HTMLResponse)
def child_journal(request: Request, child_id: str | None = None, db: Session = Depends(get_db)):
    sess = _get_session_optional(request, db)
    if sess is None:
        return RedirectResponse("/login", status_code=303)
    ctx, target_db = _child_base_context(db, sess, "journal", child_id, request=request)
    if target_db and ctx["current_child"]:
        rep = _build_report_vm(db, target_db)
        palette = ["bg-emerald-500", "bg-indigo-500", "bg-amber-400", "bg-rose-400"]
        ctx["current_child"]["category_split"] = [
            {
                "label": CATEGORY_LABELS.get(g["category"], g["category"]),
                "pct": g["pct"],
                "color_class": palette[i % len(palette)],
            }
            for i, g in enumerate(rep["category_breakdown"][:4])
        ]
    return _render(request, "child/journal.html", ctx)


@router.post("/child/reflection")
def child_save_reflection(
    request: Request,
    mood: str = Form(...),
    note: str = Form(...),
    db: Session = Depends(get_db),
):
    sess = _get_session_optional(request, db)
    if sess is None:
        return RedirectResponse("/login", status_code=303)
    _, target_db = _child_base_context(db, sess, "journal", None)
    if target_db is not None:
        _REFLECTIONS[target_db.id] = {"mood": mood.strip(), "note": note.strip()}
    return RedirectResponse("/child/journal", status_code=303)


@router.post("/requests/children/{child_id}", status_code=status.HTTP_201_CREATED, dependencies=[Depends(require_csrf)])
def create_child_web_request(
    child_id: str,
    body: WebChildRequestIn,
    request: Request,
    user: User = Depends(require_role("parent", "child-view")),
    db: Session = Depends(get_db),
):
    """Cho phép trẻ gửi yêu cầu ngay trên giao diện web (khi chưa chạy agent)."""
    child = child_for_reader(db, user, child_id)
    device = db.scalar(
        select(Device).where(Device.child_id == child.id, Device.status == "active").order_by(Device.enrolled_at)
    )
    if device is None:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "Hồ sơ này chưa có thiết bị nào được ghép nối (hãy tạo/seed thiết bị trước).",
        )
    subject = (body.subject or "").strip().lower().rstrip(".") if body.type == "false_block" else None
    if body.type == "false_block" and not _HOST.match(subject or ""):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "Vui lòng nhập tên miền hợp lệ (VD: scratch.mit.edu, không gồm https://).",
        )

    req = ChildRequest(
        child_id=child.id,
        device_id=device.id,
        type=body.type,
        subject=subject,
        minutes=(body.minutes or 15) if body.type == "more_time" else None,
        message=body.message,
    )
    db.add(req)
    db.flush()
    write_audit(
        db,
        action="request.create",
        ip=client_ip(request),
        actor_id=user.id,
        target=f"child:{child.id}",
        new={"request_id": req.id, "type": req.type, "subject": subject},
    )
    db.commit()
    return {"id": req.id, "status": req.status}
