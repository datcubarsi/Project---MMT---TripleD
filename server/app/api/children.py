"""Quản lý hồ sơ trẻ (1 phụ huynh : n trẻ) và tài khoản child-view để trẻ xem báo cáo + nhật ký luật (NT5)."""
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, EmailStr, Field, field_validator
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.auth import _check_password_strength
from app.api.policy import notify_policy_changed
from app.db import get_db
from app.models.user import Role, User
from app.models.child import Child, DEFAULT_AGE_GROUP
from app.security.deps import client_ip, get_current_user, require_csrf, require_role
from app.security.ownership import child_for_parent
from app.security.passwords import hash_password
from app.services.audit import write_audit
from app.services.policy_service import (
    age_group_policy_preset, apply_policy, defaults_for_age_group, get_or_create_policy, verify_and_audit_policy,
)

router = APIRouter(prefix="/children", tags=["children"])


AgeGroup = Literal["6-8", "9-11", "12-14", "15-17"]


class ChildIn(BaseModel):
    display_name: str = Field(min_length=1, max_length=60)
    age_group: AgeGroup = DEFAULT_AGE_GROUP


class ChildPatch(BaseModel):
    age_group: AgeGroup


class ChildOut(BaseModel):
    id: str
    display_name: str
    age_group: str
    daily_limit_min: int
    quota_weekday_min: int
    quota_weekend_min: int
    created_at: datetime


def _child_out(db: Session, child: Child) -> ChildOut:
    pol = get_or_create_policy(db, child.id, age_group=child.age_group)
    check = verify_and_audit_policy(db, pol, source="api.children.out")
    d = defaults_for_age_group(child.age_group)
    return ChildOut(
        id=child.id,
        display_name=child.display_name,
        age_group=child.age_group,
        daily_limit_min=d["daily_limit_min"],
        quota_weekday_min=int(check.valid_data.get("quota_weekday_min", d["quota_weekday_min"])),
        quota_weekend_min=int(check.valid_data.get("quota_weekend_min", d["quota_weekend_min"])),
        created_at=child.created_at,
    )


class ViewAccountIn(BaseModel):
    email: EmailStr
    password: str

    @field_validator("password")
    @classmethod
    def _pw(cls, v):
        return _check_password_strength(v)


@router.post("", response_model=ChildOut, status_code=status.HTTP_201_CREATED, dependencies=[Depends(require_csrf)])
def create_child(body: ChildIn, request: Request, user: User = Depends(require_role("parent")),
                 db: Session = Depends(get_db)):
    child = Child(parent_id=user.id, display_name=body.display_name.strip(), age_group=body.age_group)
    db.add(child)
    db.flush()
    pol = get_or_create_policy(db, child.id, age_group=child.age_group)
    write_audit(db, action="child.create", ip=client_ip(request), actor_id=user.id, target=f"child:{child.id}",
                new={"age_group": child.age_group,
                     "quota_weekday_min": pol.data.get("quota_weekday_min"),
                     "quota_weekend_min": pol.data.get("quota_weekend_min")})
    db.commit()
    return _child_out(db, child)


@router.patch("/{child_id}", response_model=ChildOut, dependencies=[Depends(require_csrf)])
def update_child(child_id: str, body: ChildPatch, request: Request,
                 user: User = Depends(require_role("parent")), db: Session = Depends(get_db)):
    child = child_for_parent(db, user, child_id)
    old_age_group = child.age_group
    child.age_group = body.age_group

    pol = get_or_create_policy(db, child.id, age_group=child.age_group)
    check = verify_and_audit_policy(db, pol, ip=client_ip(request), actor_id=user.id, source="api.children.patch")
    valid_old = check.valid_data
    old_snapshot = {
        "age_group": old_age_group,
        "quota_weekday_min": valid_old.get("quota_weekday_min"),
        "quota_weekend_min": valid_old.get("quota_weekend_min"),
        "blocked_categories": list(valid_old.get("blocked_categories", [])),
        "category_budgets_min": dict(valid_old.get("category_budgets_min", {})),
        "apps": [a.get("name") for a in valid_old.get("apps", []) if isinstance(a, dict)],
    }

    policy_version = None
    if old_age_group != child.age_group:
        d = defaults_for_age_group(child.age_group)
        preset = age_group_policy_preset(child.age_group)
        new_data = dict(valid_old)
        new_data["quota_weekday_min"] = d["quota_weekday_min"]
        new_data["quota_weekend_min"] = d["quota_weekend_min"]
        new_data["schedule"] = preset["schedule"]
        new_data["app_mode"] = preset["app_mode"]
        new_data["apps"] = preset["apps"]
        new_data["blocked_categories"] = preset["blocked_categories"]
        new_data["category_budgets_min"] = preset["category_budgets_min"]
        _, pol = apply_policy(db, child.id, new_data, user.id, ip=client_ip(request), source="api.children.patch")
        policy_version = pol.version
        active_data = pol.data
    else:
        active_data = valid_old

    new_snapshot = {
        "age_group": child.age_group,
        "quota_weekday_min": active_data.get("quota_weekday_min"),
        "quota_weekend_min": active_data.get("quota_weekend_min"),
        "blocked_categories": list(active_data.get("blocked_categories", [])),
        "category_budgets_min": dict(active_data.get("category_budgets_min", {})),
        "apps": [a.get("name") for a in active_data.get("apps", []) if isinstance(a, dict)],
    }
    write_audit(db, action="child.update", ip=client_ip(request), actor_id=user.id, target=f"child:{child.id}",
                old=old_snapshot, new=new_snapshot)
    db.commit()
    if policy_version is not None:
        notify_policy_changed(db, child.id, policy_version)
    return _child_out(db, child)


@router.get("", response_model=list[ChildOut])
def list_children(user: User = Depends(require_role("parent", "child-view")), db: Session = Depends(get_db)):
    q = select(Child).order_by(Child.created_at)
    # Lọc quyền ngay ở truy vấn
    q = q.where(Child.parent_id == user.id) if user.role == Role.parent.value else q.where(Child.id == user.child_id)
    children = db.scalars(q).all()
    out = [_child_out(db, c) for c in children]
    db.commit()
    return out


@router.delete("/{child_id}", status_code=status.HTTP_204_NO_CONTENT, dependencies=[Depends(require_csrf)])
def delete_child(child_id: str, request: Request, user: User = Depends(require_role("parent")),
                 db: Session = Depends(get_db)):
    """Xóa hồ sơ trẻ và mọi thứ liên quan (thiết bị, sự kiện, chính sách, yêu cầu...) nhờ ON DELETE CASCADE."""
    child = child_for_parent(db, user, child_id)
    # tài khoản child-view không có khóa ngoại (tránh vòng phụ thuộc) nên xóa tay
    db.execute(delete(User).where(User.child_id == child.id, User.role == Role.child_view.value))
    write_audit(db, action="child.delete", ip=client_ip(request), actor_id=user.id, target=f"child:{child.id}")
    db.delete(child)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{child_id}/view-account", status_code=status.HTTP_201_CREATED, dependencies=[Depends(require_csrf)])
def create_view_account(child_id: str, body: ViewAccountIn, request: Request,
                        user: User = Depends(require_role("parent")), db: Session = Depends(get_db)):
    """Tạo tài khoản chỉ-xem cho trẻ: đọc báo cáo, chính sách và nhật ký thay đổi luật của chính mình."""
    child = child_for_parent(db, user, child_id)
    acct = User(email=body.email.lower(), full_name=child.display_name, role=Role.child_view.value,
                child_id=child.id, password_hash=hash_password(body.password))
    db.add(acct)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Email này đã được dùng.")
    write_audit(db, action="child.view_account_create", ip=client_ip(request), actor_id=user.id,
                target=f"child:{child.id}", new={"account_id": acct.id})
    db.commit()
    return {"id": acct.id, "email": acct.email, "role": acct.role}
