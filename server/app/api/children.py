"""Quản lý hồ sơ trẻ (1 phụ huynh : n trẻ) và tài khoản child-view để trẻ xem báo cáo + nhật ký luật (NT5)."""
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, EmailStr, Field, field_validator
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.auth import _check_password_strength
from app.db import get_db
from app.models.user import Role, User
from app.models.child import Child
from app.security.deps import client_ip, get_current_user, require_csrf, require_role
from app.security.ownership import child_for_parent
from app.security.passwords import hash_password
from app.services.audit import write_audit
from app.services.policy_service import get_or_create_policy

router = APIRouter(prefix="/children", tags=["children"])


class ChildIn(BaseModel):
    display_name: str = Field(min_length=1, max_length=60)


class ChildOut(BaseModel):
    id: str
    display_name: str
    created_at: datetime

    model_config = {"from_attributes": True}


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
    child = Child(parent_id=user.id, display_name=body.display_name.strip())
    db.add(child)
    db.flush()
    get_or_create_policy(db, child.id)  # chính sách mặc định cho trẻ 6-11 tuổi
    write_audit(db, action="child.create", ip=client_ip(request), actor_id=user.id, target=f"child:{child.id}")
    db.commit()
    return child


@router.get("", response_model=list[ChildOut])
def list_children(user: User = Depends(require_role("parent", "child-view")), db: Session = Depends(get_db)):
    q = select(Child).order_by(Child.created_at)
    # Lọc quyền ngay ở truy vấn
    q = q.where(Child.parent_id == user.id) if user.role == Role.parent.value else q.where(Child.id == user.child_id)
    return db.scalars(q).all()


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
