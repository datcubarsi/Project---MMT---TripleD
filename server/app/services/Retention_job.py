"""Tác vụ tự động xóa dữ liệu quá hạn (mặc định 90 ngày) và dọn token/phiên/mã ghép đã hết hạn,
cùng các hàm xóa dữ liệu theo yêu cầu ('Xóa toàn bộ dữ liệu của con tôi')."""
import asyncio
import logging
from datetime import timedelta

from fastapi.concurrency import run_in_threadpool
from sqlalchemy import delete, or_, select
from sqlalchemy.orm import Session

from app.config import settings
from app.db import SessionLocal, utcnow
from app.models.user import AuthSession
from app.models.command import ChildRequest, Command
from app.models.device import Device, DeviceToken, EnrollCode
from app.models.event import Event

log = logging.getLogger("ogk.retention")


def run_once(db: Session) -> dict:
    now = utcnow()
    cutoff = now - timedelta(days=settings.retention_days)
    counts = {
        "events": db.execute(delete(Event).where(Event.ts < cutoff)).rowcount,
        "child_requests": db.execute(delete(ChildRequest).where(ChildRequest.created_at < cutoff)).rowcount,
        "commands": db.execute(delete(Command).where(Command.created_at < cutoff)).rowcount,
        "sessions": db.execute(delete(AuthSession).where(AuthSession.expires_at <= now)).rowcount,
        "device_tokens": db.execute(
            delete(DeviceToken).where(or_(DeviceToken.expires_at <= now, DeviceToken.revoked.is_(True)))
        ).rowcount,
        "enroll_codes": db.execute(delete(EnrollCode).where(EnrollCode.expires_at <= now - timedelta(days=1))).rowcount,
    }
    db.commit()
    return counts


def delete_child_data(db: Session, child_id: str) -> dict:
    """Xóa sự kiện, yêu cầu và lệnh của một trẻ. Không commit; người gọi ghi audit rồi commit."""
    device_ids = list(db.scalars(select(Device.id).where(Device.child_id == child_id)))
    counts = {
        "events": db.execute(delete(Event).where(Event.child_id == child_id)).rowcount,
        "child_requests": db.execute(delete(ChildRequest).where(ChildRequest.child_id == child_id)).rowcount,
        "commands": db.execute(delete(Command).where(Command.device_id.in_(device_ids))).rowcount if device_ids else 0,
    }
    return counts


def _job() -> None:
    with SessionLocal() as db:
        log.info("retention: %s", run_once(db))


async def retention_loop(initial_delay_sec: int = 60) -> None:
    await asyncio.sleep(initial_delay_sec)
    while True:
        try:
            await run_in_threadpool(_job)
        except Exception:  # không để vòng lặp chết vì một lần lỗi
            log.exception("retention job failed")
        await asyncio.sleep(settings.retention_interval_hours * 3600)
