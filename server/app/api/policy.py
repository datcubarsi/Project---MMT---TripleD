"""Chính sách: phụ huynh đặt luật, trẻ xem luật của mình (NT5), agent tải bản đã ký (HMAC)."""
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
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
    PolicyData, apply_policy, defaults_for_age_group, effective_data, get_or_create_policy,
    mandatory_conflicts, seal_policy, verify_and_audit_policy,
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
    conflicts = mandatory_conflicts(new_data)
    if conflicts:  # NT6: an toàn có ưu tiên tuyệt đối
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                            f"Không thể chặn tên miền thuộc danh sách miễn chặn vĩnh viễn: {', '.join(conflicts)}")
    old, pol = apply_policy(db, child.id, new_data, user.id, ip=client_ip(request), source="api.policy.update")
    write_audit(db, action="policy.update", ip=client_ip(request), actor_id=user.id,
                target=f"child:{child.id}", old=old, new=new_data)
    db.commit()
    notified = notify_policy_changed(db, child.id, pol.version)
    return {"child_id": child.id, "version": pol.version, "data": effective_data(pol.data), "devices_notified": notified}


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
