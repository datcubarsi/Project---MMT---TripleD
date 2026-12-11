"""Kiểm tra quyền sở hữu ở tầng truy vấn (chống IDOR). Không có quyền thì trả 404, không lộ việc đối tượng có tồn tại."""
from fastapi import HTTPException, status
from sqlalchemy.orm import Session
from sqlalchemy import select

from app.models.child import Child, ChildSupervisor
from app.models.device import Device
from app.models.user import User, Role

def _not_found() -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy.")


def child_for_parent(db: Session, user: User, child_id: str) -> Child:
    child = db.get(Child, child_id)
    if child is None or user.role != Role.parent.value or child.parent_id != user.id:
        raise _not_found()
    return child


def child_for_reader(db: Session, user: User, child_id: str) -> Child:
    """Người được ĐỌC dữ liệu của trẻ: phụ huynh sở hữu, hoặc tài khoản child-view gắn đúng trẻ đó (NT5)."""
    child = db.get(Child, child_id)
    if child is None:
        raise _not_found()
    if user.role == Role.parent.value and child.parent_id == user.id:
        return child
    if user.role == Role.child_view.value and user.child_id == child.id:
        return child
    raise _not_found()


def device_for_parent(db: Session, user: User, device_id: str) -> Device:
    device = db.get(Device, device_id)
    if device is None or user.role != Role.parent.value or device.parent_id != user.id:
        raise _not_found()
    return device
