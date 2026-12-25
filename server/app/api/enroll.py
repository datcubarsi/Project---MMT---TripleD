"""Ghép đôi thiết bị (enrollment): mã 8 ký tự hạn 10 phút -> device_id + cặp token + khóa HMAC của thiết bị.
Việc phụ huynh tạo mã chính là điểm ghi nhận sự đồng ý theo Nghị định 13/2023, nên mọi bước đều ghi audit."""
import hashlib
import secrets
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.config import settings
from app.db import get_db, utcnow
from app.models.child import Child, DEFAULT_AGE_GROUP
from app.models.device import Device, DeviceToken, EnrollCode
from app.models.user import User
from app.security.deps import client_ip, hash_token, require_csrf, require_role
from app.security.devices_auth import authenticate_device_token, get_current_device, issue_token_pair
from app.security.ownership import child_for_parent, device_for_parent
from app.security.passwords import verify_password
from app.security.rate_limit import rate_limit
from app.services.audit import write_audit
from app.services.policy_signer import derive_device_key
from app.services.ws_manager import manager, push_from_sync

router = APIRouter(prefix="/enroll", tags=["enroll"])

_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # bỏ O/0/I/1 để dễ gõ


def _hash_code(code: str) -> str:
    return hashlib.sha256(code.strip().upper().encode()).hexdigest()


class CodeIn(BaseModel):
    child_id: str


class ClaimIn(BaseModel):
    code: str = Field(min_length=8, max_length=16)
    fingerprint: str = Field(min_length=8, max_length=256)
    device_name: str = Field(min_length=1, max_length=80)


class RefreshIn(BaseModel):
    refresh_token: str = Field(min_length=20, max_length=200)


class UninstallIn(BaseModel):
    parent_email: EmailStr
    parent_password: str = Field(min_length=1, max_length=128)


@router.post("/code", dependencies=[Depends(require_csrf)])
def create_code(body: CodeIn, request: Request, user: User = Depends(require_role("parent")),
                db: Session = Depends(get_db)):
    child = child_for_parent(db, user, body.child_id)
    code = "".join(secrets.choice(_ALPHABET) for _ in range(settings.enroll_code_length))
    expires = utcnow() + timedelta(minutes=settings.enroll_code_ttl_min)
    db.add(EnrollCode(parent_id=user.id, child_id=child.id, code_hash=_hash_code(code), expires_at=expires))
    write_audit(db, action="enroll.code_create", ip=client_ip(request), actor_id=user.id, target=f"child:{child.id}")
    db.commit()
    return {"code": code, "expires_at": expires.isoformat() + "Z"}  # mã chỉ hiện đúng một lần; DB chỉ giữ băm


@router.post("/claim", dependencies=[Depends(rate_limit("claim", settings.enroll_claim_rate))])
def claim(body: ClaimIn, request: Request, db: Session = Depends(get_db)):
    ip, now = client_ip(request), utcnow()
    bad = HTTPException(status.HTTP_400_BAD_REQUEST, "Mã ghép đôi không hợp lệ hoặc đã hết hạn.")

    ec = db.scalar(select(EnrollCode).where(EnrollCode.code_hash == _hash_code(body.code)))
    if ec is None or ec.used_at is not None or ec.expires_at <= now:
        write_audit(db, action="enroll.claim_failed", ip=ip)
        db.commit()
        raise bad
    # Đánh dấu đã dùng một cách nguyên tử: hai agent claim cùng lúc thì chỉ một bên thắng
    res = db.execute(update(EnrollCode).where(EnrollCode.id == ec.id, EnrollCode.used_at.is_(None)).values(used_at=now))
    if res.rowcount != 1:
        db.rollback()
        raise bad

    fp_hash = hashlib.sha256(body.fingerprint.encode()).hexdigest()
    # Cài lại cùng một máy: thu hồi thiết bị cũ có cùng fingerprint
    for old in db.scalars(select(Device).where(Device.parent_id == ec.parent_id, Device.fingerprint_hash == fp_hash,
                                               Device.status == "active")):
        old.status = "revoked"
        db.execute(update(DeviceToken).where(DeviceToken.device_id == old.id).values(revoked=True))

    device = Device(child_id=ec.child_id, parent_id=ec.parent_id, name=body.device_name.strip(),
                    fingerprint_hash=fp_hash, consent_by=ec.parent_id)
    db.add(device)
    db.flush()
    tokens = issue_token_pair(db, device.id)
    child = db.get(Child, device.child_id)
    age_group = child.age_group if child is not None else DEFAULT_AGE_GROUP
    write_audit(db, action="device.enroll", ip=ip, actor_id=ec.parent_id, target=f"child:{ec.child_id}",
                new={"device_id": device.id, "device_name": device.name, "consent_by": ec.parent_id})
    db.commit()
    return {
        "device_id": device.id,
        "child_id": device.child_id,
        "age_group": age_group,
        **tokens,
        "device_key": derive_device_key(device.id).hex(),  # chỉ trao một lần qua TLS; agent cất bằng DPAPI
        "server_time": now.isoformat() + "Z",
    }


@router.post("/refresh", dependencies=[Depends(rate_limit("refresh", settings.refresh_rate))])
def refresh(body: RefreshIn, request: Request, db: Session = Depends(get_db)):
    found = authenticate_device_token(db, body.refresh_token, kind="refresh")
    if found is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Refresh token không hợp lệ hoặc đã hết hạn.")
    device, old = found
    old.revoked = True  # xoay vòng: mỗi refresh token chỉ dùng được một lần
    tokens = issue_token_pair(db, device.id)
    db.commit()
    return tokens


@router.get("/devices")
def list_devices(user: User = Depends(require_role("parent")), db: Session = Depends(get_db)):
    rows = db.scalars(select(Device).where(Device.parent_id == user.id).order_by(Device.enrolled_at)).all()
    return [
        {"id": d.id, "child_id": d.child_id, "name": d.name, "status": d.status,
         "enrolled_at": d.enrolled_at.isoformat() + "Z",
         "last_seen_at": d.last_seen_at.isoformat() + "Z" if d.last_seen_at else None,
         "online": manager.is_online(d.id), "locked": d.locked, "used_today_sec": d.used_today_sec,
         "tray_visible": bool(getattr(d, "tray_visible", True)),
         "monitoring_paused_reason": getattr(d, "monitoring_paused_reason", None),
         "agent_version": d.agent_version, "clock_skew_sec": d.clock_skew_sec}
        for d in rows
    ]


@router.delete("/devices/{device_id}", status_code=status.HTTP_204_NO_CONTENT, dependencies=[Depends(require_csrf)])
def revoke_device(device_id: str, request: Request, user: User = Depends(require_role("parent")),
                  db: Session = Depends(get_db)):
    """Gỡ thiết bị: thu hồi mọi token (danh sách thu hồi) và báo cho agent nếu đang online."""
    device = device_for_parent(db, user, device_id)
    device.status = "revoked"
    db.execute(update(DeviceToken).where(DeviceToken.device_id == device.id).values(revoked=True))
    write_audit(db, action="device.revoke", ip=client_ip(request), actor_id=user.id,
                target=f"child:{device.child_id}", new={"device_id": device.id})
    db.commit()
    push_from_sync(device.id, {"type": "revoked"})
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/uninstall")
def legal_uninstall(
    body: UninstallIn,
    request: Request,
    device: Device = Depends(get_current_device),
    db: Session = Depends(get_db),
):
    """Quy trình gỡ cài đặt hợp pháp trên máy trẻ (F4): phải nhập đúng mật khẩu phụ huynh và ghi sự kiện gỡ."""
    parent = db.get(User, device.parent_id)
    if (
        parent is None
        or parent.email.lower() != body.parent_email.lower()
        or not verify_password(body.parent_password, parent.password_hash)
    ):
        write_audit(
            db,
            action="device.uninstall_failed",
            ip=client_ip(request),
            target=f"child:{device.child_id}",
            new={"device_id": device.id},
        )
        db.commit()
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Email hoặc mật khẩu phụ huynh không đúng.")

    device.status = "revoked"
    db.execute(update(DeviceToken).where(DeviceToken.device_id == device.id).values(revoked=True))
    write_audit(
        db,
        action="device.uninstall",
        ip=client_ip(request),
        actor_id=parent.id,
        target=f"child:{device.child_id}",
        new={"device_id": device.id, "device_name": device.name},
    )
    db.commit()
    return {"status": "uninstalled", "device_id": device.id}
