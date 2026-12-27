"""Chính sách: phụ huynh đặt luật, trẻ xem luật của mình (NT5), agent tải bản đã ký (HMAC)."""
from datetime import timedelta
from typing import Literal

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db, utcnow
from app.models.child import Child, DEFAULT_AGE_GROUP
from app.models.device import Device
from app.models.user import User
from app.security.deps import client_ip, require_csrf, require_role
from app.security.devices_auth import get_current_device
from app.security.ownership import child_for_parent, child_for_reader
from app.services.audit import write_audit
from app.services.policy_service import (
    PolicyData, _covered, always_allowed_domains, apply_policy, defaults_for_age_group, effective_data,
    expand_blocked_domains, extract_root_domain, get_or_create_policy, mandatory_conflicts,
    normalize_domain_host, reconcile_domain_lists, seal_policy, verify_and_audit_policy,
)
from app.services.policy_signer import sign_policy
from app.services.ws_manager import push_from_sync

router = APIRouter(prefix="/policy", tags=["policy"])


def notify_policy_changed(db: Session, child_id: str, version: int) -> int:
    """Đẩy thông báo qua WebSocket để agent tải ngay (nếu offline, agent sẽ thấy lệch version ở nhịp tim kế tiếp, tối đa 60 giây)."""
    ids = db.scalars(select(Device.id).where(Device.child_id == child_id, Device.status == "active")).all()
    return sum(push_from_sync(i, {"type": "policy_changed", "version": version}) for i in ids)


@router.get("/children/{child_id}")
def read_policy(child_id: str, request: Request, user: User = Depends(require_role("parent", "child-view")),
                db: Session = Depends(get_db)):
    child = child_for_reader(db, user, child_id)
    pol = get_or_create_policy(db, child.id)
    check = verify_and_audit_policy(db, pol, ip=client_ip(request), actor_id=user.id, source="api.policy.read")
    db.commit()
    out = {
        "child_id": child.id,
        "version": check.valid_version,
        "data": effective_data(check.valid_data),
        "updated_at": pol.updated_at.isoformat() + "Z",
        "tampered": check.tampered,
    }
    if check.tampered:
        out["tamper_alert"] = check.to_alert_dict()
    return out


@router.put("/children/{child_id}", dependencies=[Depends(require_csrf)])
def update_policy(child_id: str, body: PolicyData, request: Request,
                  user: User = Depends(require_role("parent")), db: Session = Depends(get_db)):
    child = child_for_parent(db, user, child_id)
    new_data = body.model_dump()
    new_data["blocked_domains"] = expand_blocked_domains(new_data.get("blocked_domains") or [])
    conflicts = mandatory_conflicts(new_data)
    if conflicts:  # NT6: an toàn có ưu tiên tuyệt đối
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                            f"Không thể chặn tên miền thuộc danh sách miễn chặn vĩnh viễn: {', '.join(conflicts)}")
    new_data = reconcile_domain_lists(new_data, prefer="block")
    old, pol = apply_policy(db, child.id, new_data, user.id, ip=client_ip(request), source="api.policy.update")
    write_audit(db, action="policy.update", ip=client_ip(request), actor_id=user.id,
                target=f"child:{child.id}", old=old, new=new_data)
    db.commit()
    notified = notify_policy_changed(db, child.id, pol.version)
    return {"child_id": child.id, "version": pol.version, "data": effective_data(pol.data), "devices_notified": notified}


class DomainRuleIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    domain: str = Field(..., min_length=1, max_length=253)
    include_root: bool = True


def _apply_domain_rule(
    child_id: str,
    body: DomainRuleIn,
    request: Request,
    user: User,
    db: Session,
    *,
    action: Literal["block", "allow"],
) -> dict:
    child = child_for_parent(db, user, child_id)
    try:
        domain = normalize_domain_host(body.domain)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc

    root_domain = extract_root_domain(domain)
    targets = {domain, root_domain} if (action == "block" and body.include_root) else {domain}

    if action == "block" and any(_covered(cand, m) for cand in targets for m in always_allowed_domains()):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"Không thể chặn tên miền thuộc danh sách miễn chặn vĩnh viễn: {domain}",
        )

    pol_cur = get_or_create_policy(db, child.id, age_group=child.age_group)
    check = verify_and_audit_policy(
        db,
        pol_cur,
        ip=client_ip(request),
        actor_id=user.id,
        source=f"api.policy.domain_{action}",
    )
    new_data = dict(check.valid_data)
    if action == "block":
        new_data["blocked_domains"] = sorted(set(new_data.get("blocked_domains") or []) | targets)
    else:
        new_data["allowed_domains"] = sorted(set(new_data.get("allowed_domains") or []) | targets)
    new_data = reconcile_domain_lists(new_data, prefer=action)

    old, pol = apply_policy(
        db,
        child.id,
        new_data,
        user.id,
        ip=client_ip(request),
        source=f"api.policy.domain_{action}",
    )
    write_audit(
        db,
        action="policy.update",
        ip=client_ip(request),
        actor_id=user.id,
        target=f"child:{child.id}",
        old=old,
        new=new_data,
    )
    db.commit()
    notified = notify_policy_changed(db, child.id, pol.version)
    return {
        "child_id": child.id,
        "domain": domain,
        "root_domain": root_domain,
        "added_domains": sorted(targets),
        "action": action,
        "version": pol.version,
        "data": effective_data(pol.data),
        "devices_notified": notified,
    }


def _remove_domain_rule(
    child_id: str,
    raw_domain: str | None,
    body: DomainRuleIn | None,
    request: Request,
    user: User,
    db: Session,
    *,
    list_key: Literal["blocked_domains", "allowed_domains"],
) -> dict:
    child = child_for_parent(db, user, child_id)
    candidate = raw_domain if raw_domain is not None else (body.domain if body is not None else "")
    if not candidate or not candidate.strip():
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Cần cung cấp tên miền muốn xóa (?domain=... hoặc JSON body).")
    try:
        domain = normalize_domain_host(candidate)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc

    root_domain = extract_root_domain(domain)
    pol_cur = get_or_create_policy(db, child.id, age_group=child.age_group)
    check = verify_and_audit_policy(
        db,
        pol_cur,
        ip=client_ip(request),
        actor_id=user.id,
        source=f"api.policy.domain_remove_{list_key}",
    )
    new_data = dict(check.valid_data)
    existing = list(new_data.get(list_key) or [])
    remaining = [d for d in existing if not _covered(d, domain)]

    # Nếu xóa chính xác 1 subdomain đã lưu (và không còn subdomain nào khác thuộc tên miền gốc), gỡ luôn tên miền gốc đi kèm
    if (
        list_key == "blocked_domains"
        and domain != root_domain
        and domain in existing
        and root_domain in remaining
        and not any(_covered(d, root_domain) and d != root_domain for d in remaining)
    ):
        remaining = [d for d in remaining if d != root_domain]

    removed = sorted(set(existing) - set(remaining))
    notified = 0
    version = check.valid_version
    final_data = check.valid_data

    if removed:
        new_data[list_key] = sorted(remaining)
        old, pol = apply_policy(
            db,
            child.id,
            new_data,
            user.id,
            ip=client_ip(request),
            source=f"api.policy.domain_remove_{list_key}",
        )
        write_audit(
            db,
            action="policy.update",
            ip=client_ip(request),
            actor_id=user.id,
            target=f"child:{child.id}",
            old=old,
            new=new_data,
        )
        db.commit()
        notified = notify_policy_changed(db, child.id, pol.version)
        version = pol.version
        final_data = pol.data

    return {
        "child_id": child.id,
        "domain": domain,
        "root_domain": root_domain,
        "removed_domains": removed,
        "action": "unblock" if list_key == "blocked_domains" else "unallow",
        "version": version,
        "data": effective_data(final_data),
        "devices_notified": notified,
    }


@router.get("/children/{child_id}/domains")
def read_child_domains(
    child_id: str,
    request: Request,
    user: User = Depends(require_role("parent", "child-view")),
    db: Session = Depends(get_db),
):
    """Đọc danh sách tên miền chặn riêng, ngoại lệ cho phép và danh sách miễn chặn NT6 của trẻ."""
    child = child_for_reader(db, user, child_id)
    pol = get_or_create_policy(db, child.id)
    check = verify_and_audit_policy(db, pol, ip=client_ip(request), actor_id=user.id, source="api.policy.domains_read")
    db.commit()
    eff = effective_data(check.valid_data)
    return {
        "child_id": child.id,
        "version": check.valid_version,
        "blocked_domains": eff.get("blocked_domains", []),
        "allowed_domains": eff.get("allowed_domains", []),
        "custom_allowed_domains": list(check.valid_data.get("allowed_domains") or []),
        "always_allowed_domains": list(always_allowed_domains()),
    }


@router.post("/children/{child_id}/domains/block", dependencies=[Depends(require_csrf)])
def block_custom_domain(
    child_id: str,
    body: DomainRuleIn,
    request: Request,
    user: User = Depends(require_role("parent")),
    db: Session = Depends(get_db),
):
    """Thêm domain vào mục chặn riêng (mặc định chặn kèm domain gốc + toàn bộ subdomain) và đẩy ngay xuống Agent."""
    return _apply_domain_rule(child_id, body, request, user, db, action="block")


@router.delete("/children/{child_id}/domains/block", dependencies=[Depends(require_csrf)])
def unblock_custom_domain(
    child_id: str,
    request: Request,
    domain: str | None = Query(None, min_length=1, max_length=253),
    body: DomainRuleIn | None = Body(None),
    user: User = Depends(require_role("parent")),
    db: Session = Depends(get_db),
):
    """Xóa domain (và các subdomain thuộc nó) khỏi mục chặn riêng, rồi đẩy ngay xuống Agent."""
    return _remove_domain_rule(child_id, domain, body, request, user, db, list_key="blocked_domains")


@router.post("/children/{child_id}/domains/allow", dependencies=[Depends(require_csrf)])
def allow_custom_domain(
    child_id: str,
    body: DomainRuleIn,
    request: Request,
    user: User = Depends(require_role("parent")),
    db: Session = Depends(get_db),
):
    """Mở chặn / thêm 1 tên miền vào ngoại lệ cho phép (gỡ khỏi mục chặn riêng nếu có) và đẩy ngay xuống Agent."""
    return _apply_domain_rule(child_id, body, request, user, db, action="allow")


@router.delete("/children/{child_id}/domains/allow", dependencies=[Depends(require_csrf)])
def remove_allowed_domain(
    child_id: str,
    request: Request,
    domain: str | None = Query(None, min_length=1, max_length=253),
    body: DomainRuleIn | None = Body(None),
    user: User = Depends(require_role("parent")),
    db: Session = Depends(get_db),
):
    """Xóa domain (và các subdomain thuộc nó) khỏi danh sách ngoại lệ cho phép, rồi đẩy ngay xuống Agent."""
    return _remove_domain_rule(child_id, domain, body, request, user, db, list_key="allowed_domains")


@router.get("/device")
def device_policy(request: Request, version: int | None = None, device: Device = Depends(get_current_device),
                  db: Session = Depends(get_db)):
    """Agent tải chính sách. Gửi ?version=<đang có>; nếu còn mới nhất thì chỉ nhận {up_to_date: true}."""
    pol = get_or_create_policy(db, device.child_id)
    check = verify_and_audit_policy(db, pol, ip=client_ip(request), actor_id=None, source="api.policy.device")
    db.commit()
    child = db.get(Child, device.child_id)
    age_group = child.age_group if child is not None else DEFAULT_AGE_GROUP
    d_age = defaults_for_age_group(age_group)
    paused_until = (
        child.paused_until.isoformat() + "Z"
        if (child is not None and child.paused_until is not None and child.paused_until > utcnow())
        else None
    )
    if check.tampered:
        # Không bao giờ ký lại dữ liệu bị chỉnh sửa trong DB: trả cờ tampered + chữ ký rỗng để Agent báo lỗi & giữ bản hợp lệ
        alert = check.to_alert_dict() or {}
        return {
            "up_to_date": False,
            "tampered": True,
            "tamper_alert": alert,
            "child_id": device.child_id,
            "age_group": age_group,
            "daily_limit_min": d_age["daily_limit_min"],
            "paused_until": paused_until,
            "version": check.valid_version,
            "data": effective_data(check.valid_data),
            "signature": "",
        }
    if version is not None and version == check.valid_version:
        return {"up_to_date": True, "version": check.valid_version}
    data = effective_data(check.valid_data)
    return {
        "up_to_date": False,
        "child_id": device.child_id,
        "age_group": age_group,
        "daily_limit_min": d_age["daily_limit_min"],
        "paused_until": paused_until,
        "version": check.valid_version,
        "data": data,
        # agent tự dựng lại chuỗi chuẩn {"child_id","version","data"} (sort_keys, không khoảng trắng) rồi so HMAC
        "signature": sign_policy(device.id, device.child_id, check.valid_version, data),
    }


@router.post("/children/{child_id}/pause", dependencies=[Depends(require_csrf)])
def pause_child(
    child_id: str,
    request: Request,
    hours: int = Query(2, ge=0, le=24),
    user: User = Depends(require_role("parent")),
    db: Session = Depends(get_db),
):
    """Tạm nghỉ kiểm soát trong `hours` giờ (mặc định 2h; `hours=0` để bật lại ngay), có ghi audit và đẩy xuống Agent."""
    child = child_for_parent(db, user, child_id)
    old_until = child.paused_until.isoformat() + "Z" if child.paused_until else None
    new_dt = utcnow() + timedelta(hours=hours) if hours > 0 else None
    child.paused_until = new_dt

    pol = get_or_create_policy(db, child.id, age_group=child.age_group)
    check = verify_and_audit_policy(db, pol, ip=client_ip(request), actor_id=user.id, source="api.policy.pause")
    pol.data = dict(check.valid_data)
    base_ver = max(int(pol.version) if isinstance(pol.version, int) else 0, check.valid_version)
    pol.version = base_ver + 1
    pol.updated_at = utcnow()
    pol.updated_by = user.id
    seal_policy(pol)

    new_until = new_dt.isoformat() + "Z" if new_dt else None
    write_audit(
        db,
        action="policy.pause",
        ip=client_ip(request),
        actor_id=user.id,
        target=f"child:{child.id}",
        old={"paused_until": old_until},
        new={"hours": hours, "paused_until": new_until},
    )
    db.commit()
    notified = notify_policy_changed(db, child.id, pol.version)
    return {
        "child_id": child.id,
        "paused": new_dt is not None,
        "paused_until": new_until,
        "policy_version": pol.version,
        "devices_notified": notified,
    }
