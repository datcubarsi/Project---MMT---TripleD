
from typing import Any

from sqlalchemy.orm import Session

from app.db import utcnow
from app.models.audit import AuditLog


def write_audit(
    db: Session,
    action: str,
    ip: str | None = None,
    actor_id: str | None = None,
    target: str | None = None,
    old: dict[str, Any] | None = None,
    new: dict[str, Any] | None = None,
) -> AuditLog:
    """
    Ghi nhận một sự kiện quan trọng vào AuditLog.

    Args:
        db: Database session.
        action: Tên sự kiện.
        ip: Địa chỉ IP thực hiện hành động.
        actor_id: ID người thực hiện hành động.
        target: ID đối tượng bị tác động.
        old: Dữ liệu trước khi thay đổi.
        new: Dữ liệu sau khi thay đổi.

    Returns:
        AuditLog: Bản ghi audit vừa được tạo.
    """

    log = AuditLog(
        action=action,
        ip=ip,
        actor_id=actor_id,
        target=target,
        old_value=old,
        new_value=new,
        created_at=utcnow(),
    )

    db.add(log)

    return log
