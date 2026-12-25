"""Nhận sự kiện từ agent theo lô. Lược đồ tối thiểu (NT2): từ chối mọi trường lạ; subject chỉ là tên ứng dụng/tên miền."""
import logging
from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import settings
from app.db import get_db, utcnow
from app.models.device import Device 
from app.models.event import Event
from app.security.devices_auth import get_current_device

log = logging.getLogger("ogk.events")
router = APIRouter(prefix="/events", tags=["events"])

EventType = Literal["app_start", "app_stop", "domain_query", "blocked_app", "blocked_domain",
                    "quota_warning", "locked", "unlock_request", "override_granted", "clock_tamper"]

# Chỉ chữ, số, '.', '_', '-', khoảng trắng: loại mọi ký tự làm nên URL đầy đủ (/ ? # : @ =)
_SUBJECT = r"^[A-Za-z0-9._ \-]{1,253}$"


class EventIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: str = Field(min_length=8, max_length=64, pattern=r"^[A-Za-z0-9\-]+$")  # khóa chống trùng (idempotency key)
    ts: datetime
    device_id: str
    child_id: str
    type: EventType
    subject: str = Field(pattern=_SUBJECT)
    duration_sec: int = Field(ge=0, le=86400)
    policy_id: str = Field(min_length=1, max_length=64)


class BatchIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    events: list[EventIn] = Field(min_length=1, max_length=settings.events_max_batch)


def _to_utc_naive(ts: datetime) -> datetime:
    return ts.astimezone(timezone.utc).replace(tzinfo=None) if ts.tzinfo else ts


def _row(e: EventIn, ts: datetime) -> Event:
    return Event(event_id=e.event_id, ts=ts, device_id=e.device_id, child_id=e.child_id, type=e.type,
                 subject=e.subject, duration_sec=e.duration_sec, policy_id=e.policy_id)


@router.post("/batch")
def ingest(body: BatchIn, device: Device = Depends(get_current_device), db: Session = Depends(get_db)):
    now = utcnow()
    for e in body.events:
        if e.device_id != device.id or e.child_id != device.child_id:
            log.warning(
                "POST /events/batch 403: token(device=%s, child=%s) != event(device=%s, child=%s, event_id=%s)",
                device.id, device.child_id, e.device_id, e.child_id, e.event_id,
            )
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Sự kiện không thuộc thiết bị này.")

    latest_ok = now + timedelta(minutes=settings.events_max_future_min)
    existing = set(db.scalars(select(Event.event_id).where(Event.event_id.in_([e.event_id for e in body.events]))))
    todo, seen, duplicates, rejected = [], set(), 0, 0
    for e in body.events:
        ts = _to_utc_naive(e.ts)
        if e.event_id in existing or e.event_id in seen:
            duplicates += 1
        elif ts > latest_ok:  # đồng hồ máy trẻ chạy lố: không nhận (và agent sẽ thấy lệch giờ ở heartbeat)
            rejected += 1
        else:
            seen.add(e.event_id)
            todo.append((e, ts))

    accepted = 0
    try:
        db.add_all([_row(e, ts) for e, ts in todo])
        device.last_seen_at = now
        db.commit()
        accepted = len(todo)
    except IntegrityError:  # hai lần gửi lại chạy đua nhau: rơi về chèn từng dòng
        db.rollback()
        for e, ts in todo:
            try:
                with db.begin_nested():
                    db.add(_row(e, ts))
                accepted += 1
            except IntegrityError:
                duplicates += 1
        db.get(Device, device.id).last_seen_at = now
        db.commit()
    return {"accepted": accepted, "duplicates": duplicates, "rejected": rejected}
