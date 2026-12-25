"""Nhật ký kiểm toán: ai, lúc nào, IP nào, giá trị cũ/mới. Chỉ đọc qua API (ghi do services.audit.write_audit).
Trẻ được xem nhật ký thay đổi luật của phụ huynh (NT5) nhưng không thấy IP hay định danh tài khoản."""
from fastapi import APIRouter, Depends, Query
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.db import get_db
from app.models.audit import AuditLog
from app.models.user import User
from app.security.deps import require_role
from app.security.ownership import child_for_reader

router = APIRouter(prefix="/audit", tags=["audit"])

# Những hành động liên quan đến luật/quyền của trẻ, hiển thị cho trẻ
CHILD_VISIBLE_ACTIONS = (
    "policy.update", "policy.pause", "policy.tamper_detected", "child.update", "command.create", "request.create", "request.decided",
    "task.create", "task.complete", "task.decided", "task.delete",
    "device.enroll", "device.revoke", "device.uninstall", "device.uninstall_failed", "device.clock_tamper",
    "device.tray_lost", "device.tray_restored", "data.delete_all", "report.export",
)


def _full(r: AuditLog) -> dict:
    return {"id": r.id, "ts": r.ts.isoformat() + "Z", "action_id": r.actor_id, "action": r.action, "target": r.target, "ip": r.ip,
            "old": r.old_value, "new": r.new_value}


@router.get("")
def my_audit(limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0), action: str | None = None,
             user: User = Depends(require_role("parent")), db: Session = Depends(get_db)):
    """Nhật ký hành động của chính phụ huynh (đầy đủ IP)."""
    q = select(AuditLog).where(AuditLog.actor_id == user.id)
    if action:
        q = q.where(AuditLog.action == action)
    return [_full(r) for r in db.scalars(q.order_by(desc(AuditLog.id)).limit(limit).offset(offset))]


@router.get("/children/{child_id}/rules")
def child_rules_log(child_id: str, limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0),
                    user: User = Depends(require_role("parent", "child-view")), db: Session = Depends(get_db)):
    child = child_for_reader(db, user, child_id)
    q = (select(AuditLog).where(AuditLog.target == f"child:{child.id}", AuditLog.action.in_(CHILD_VISIBLE_ACTIONS))
         .order_by(desc(AuditLog.id)).limit(limit).offset(offset))
    rows = db.scalars(q).all()
    if user.role == "parent":
        return [_full(r) for r in rows]
    # Bản dành cho trẻ: bỏ IP và id tài khoản, chỉ nói 'Phụ huynh' / 'Em'
    return [{"id": r.id, "ts": r.ts.isoformat() + "Z", "action": r.action,
             "by": "Con" if r.action in ("request.create", "task.complete") else "Phụ huynh", "old": r.old_value, "new": r.new_value}
            for r in rows]


@router.get("/admin/all")
def admin_all_audit(limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0),
                    user: User = Depends(require_role("admin")), db: Session = Depends(get_db)):
    """Nhật ký kiểm toán toàn hệ thống chỉ dành cho vai trò `admin` (RBAC F5)."""
    rows = db.scalars(select(AuditLog).order_by(desc(AuditLog.id)).limit(limit).offset(offset)).all()
    return [_full(r) for r in rows]
