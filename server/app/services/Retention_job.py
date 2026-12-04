
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session


def delete_expired_events(
    db: Session,
    event_model: Any,
    cutoff_date: datetime,
) -> int:
    """
    Xóa các Event đã quá thời hạn lưu trữ.
    """

    deleted_count = (
        db.query(event_model)
        .filter(event_model.created_at < cutoff_date)
        .delete(synchronize_session=False)
    )

    return deleted_count


def delete_expired_audit_logs(
    db: Session,
    audit_log_model: Any,
    cutoff_date: datetime,
) -> int:
    """
    Xóa các AuditLog đã quá thời hạn lưu trữ.
    """

    deleted_count = (
        db.query(audit_log_model)
        .filter(audit_log_model.created_at < cutoff_date)
        .delete(synchronize_session=False)
    )

    return deleted_count


def delete_expired_sessions(
    db: Session,
    session_model: Any,
    current_time: datetime,
) -> int:
    """
    Xóa các AuthSession đã hết hạn.
    """

    deleted_count = (
        db.query(session_model)
        .filter(session_model.expires_at < current_time)
        .delete(synchronize_session=False)
    )

    return deleted_count


def get_retention_summary(
    events_deleted: int,
    audit_logs_deleted: int,
    sessions_deleted: int,
    executed_at: datetime | None = None,
) -> dict[str, Any]:
    """
    Tổng hợp kết quả của Retention Job.
    """

    if executed_at is None:
        executed_at = datetime.now(timezone.utc)

    return {
        "executed_at": executed_at.isoformat(),
        "events_deleted": events_deleted,
        "audit_logs_deleted": audit_logs_deleted,
        "sessions_deleted": sessions_deleted,
        "total_deleted": (
            events_deleted
            + audit_logs_deleted
            + sessions_deleted
        ),
    }


def run_retention_job(
    db: Session,
    event_model: Any,
    audit_log_model: Any,
    session_model: Any,
    event_cutoff: datetime,
    audit_log_cutoff: datetime,
    current_time: datetime | None = None,
) -> dict[str, Any]:
    """
    Thực hiện toàn bộ quá trình dọn dẹp dữ liệu quá hạn.
    """

    if current_time is None:
        current_time = datetime.now(timezone.utc)

    events_deleted = delete_expired_events(
        db=db,
        event_model=event_model,
        cutoff_date=event_cutoff,
    )

    audit_logs_deleted = delete_expired_audit_logs(
        db=db,
        audit_log_model=audit_log_model,
        cutoff_date=audit_log_cutoff,
    )

    sessions_deleted = delete_expired_sessions(
        db=db,
        session_model=session_model,
        current_time=current_time,
    )

    return get_retention_summary(
        events_deleted=events_deleted,
        audit_logs_deleted=audit_logs_deleted,
        sessions_deleted=sessions_deleted,
        executed_at=current_time,
    )
