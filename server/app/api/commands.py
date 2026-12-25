"""Nhịp tim 60 giây, lệnh khẩn (khóa/mở khóa/cộng giờ) qua WebSocket kèm hàng đợi dự phòng."""
import uuid
from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.config import settings
from app.db import get_db, utcnow
from app.models.child import Child
from app.models.command import Command
from app.models.device import Device
from app.models.event import Event
from app.models.user import User
from app.security.deps import client_ip, require_csrf, require_role
from app.security.devices_auth import get_current_device
from app.security.ownership import device_for_parent
from app.services.audit import write_audit
from app.services.policy_service import get_or_create_policy, verify_and_audit_policy
from app.services.ws_manager import manager, push_from_sync

router = APIRouter(tags=["commands"])


class HeartbeatIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    policy_version: int = Field(ge=0)
    used_today_sec: int = Field(ge=0, le=86400)
    locked: bool = False
    agent_version: str | None = Field(None, max_length=20)
    agent_time: datetime | None = None  # để đối chiếu lệch/chỉnh đồng hồ (M6)


class CommandIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    device_id: str
    type: Literal["lock", "unlock", "add_time"]
    minutes: int | None = Field(None, ge=1, le=240)


def command_message(cmd: Command) -> dict:
    return {"type": "command", "id": cmd.id, "command": cmd.type, "payload": cmd.payload,
            "created_at": cmd.created_at.isoformat() + "Z"}


def create_and_push(db: Session, device: Device, ctype: str, payload: dict, actor_id: str) -> tuple[Command, bool]:
    """Tạo lệnh và thử đẩy qua WebSocket. Nếu offline, lệnh nằm hàng đợi và đi theo nhịp tim kế tiếp."""
    cmd = Command(device_id=device.id, type=ctype, payload=payload, created_by=actor_id)
    db.add(cmd)
    db.flush()
    pushed = push_from_sync(device.id, command_message(cmd))
    if pushed:
        cmd.status, cmd.delivered_at = "delivered", utcnow()
    return cmd, pushed


@router.post("/heartbeat")
def heartbeat(
    body: HeartbeatIn,
    request: Request,
    device: Device = Depends(get_current_device),
    db: Session = Depends(get_db),
):
    now = utcnow()
    prev_skew = device.clock_skew_sec
    device.last_seen_at = now
    device.last_policy_version = body.policy_version
    device.used_today_sec = body.used_today_sec
    device.locked = body.locked
    device.agent_version = body.agent_version
    pol = get_or_create_policy(db, device.child_id)
    pol_check = verify_and_audit_policy(db, pol, ip=client_ip(request), actor_id=None, source="api.heartbeat")

    skew = None
    if body.agent_time is not None:
        at = body.agent_time.astimezone(timezone.utc).replace(tzinfo=None) if body.agent_time.tzinfo else body.agent_time
        skew = int((at - now).total_seconds())  # dương = đồng hồ máy trẻ chạy nhanh hơn server
        device.clock_skew_sec = skew
        # F1 / M6: phát hiện chỉnh đồng hồ hệ thống (lệch >= 5 phút hoặc thay đổi đột ngột >= 2 phút)
        if abs(skew) >= 300 and (
            prev_skew is None or abs(prev_skew) < 300 or abs(skew - prev_skew) >= 120
        ):
            direction = "rollback" if skew < 0 else "forward"
            abs_sec = abs(skew)
            write_audit(
                db,
                action="device.clock_tamper",
                ip=client_ip(request),
                actor_id=None,
                target=f"child:{device.child_id}",
                old={"clock_skew_sec": prev_skew} if prev_skew is not None else None,
                new={
                    "device_id": device.id,
                    "device_name": device.name,
                    "clock_skew_sec": skew,
                    "direction": direction,
                },
            )
            db.add(
                Event(
                    event_id=f"clk-{uuid.uuid4().hex}",
                    ts=now,
                    device_id=device.id,
                    child_id=device.child_id,
                    type="clock_tamper",
                    subject=f"clock_{direction}_{abs_sec}s",
                    duration_sec=min(86400, abs_sec),
                    policy_id=f"v{pol_check.valid_version}",
                )
            )

    child = db.get(Child, device.child_id)
    purge_before = child.data_purged_at.isoformat() + "Z" if (child and child.data_purged_at) else None
    cmds = db.scalars(
        select(Command).where(
            Command.device_id == device.id, Command.status.in_(("pending", "delivered")),
            Command.created_at > now - timedelta(minutes=settings.command_ttl_min),
        ).order_by(Command.created_at).limit(20)
    ).all()
    for c in cmds:  # giữ trạng thái delivered tới khi agent ack; agent chống xử lý trùng theo id
        if c.delivered_at is None:
            c.status, c.delivered_at = "delivered", now
    db.commit()
    manager.notify_heartbeat(device.id)
    resp_body = {
        "server_time": now.isoformat() + "Z",
        "clock_skew_sec": skew,
        "policy_version": pol_check.valid_version,
        "policy_tampered": pol_check.tampered,
        "purge_before": purge_before,
        "commands": [command_message(c) for c in cmds],
    }
    if pol_check.tampered:
        resp_body["policy_tamper_alert"] = pol_check.to_alert_dict()
    return resp_body


@router.post("/commands", status_code=status.HTTP_201_CREATED, dependencies=[Depends(require_csrf)])
def create_command(body: CommandIn, request: Request, user: User = Depends(require_role("parent")),
                   db: Session = Depends(get_db)):
    device = device_for_parent(db, user, body.device_id)
    if device.status != "active":
        raise HTTPException(status.HTTP_409_CONFLICT, "Thiết bị đã bị gỡ.")
    if body.type == "add_time" and body.minutes is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "add_time cần trường minutes.")
    payload = {"minutes": body.minutes} if body.type == "add_time" else {}
    cmd, pushed = create_and_push(db, device, body.type, payload, user.id)
    write_audit(db, action="command.create", ip=client_ip(request), actor_id=user.id, target=f"child:{device.child_id}",
                new={"device_id": device.id, "type": body.type, **payload})
    db.commit()
    return {"id": cmd.id, "status": cmd.status, "pushed": pushed}


@router.get("/commands")
def list_commands(device_id: str, user: User = Depends(require_role("parent")), db: Session = Depends(get_db)):
    device = device_for_parent(db, user, device_id)
    rows = db.scalars(select(Command).where(Command.device_id == device.id).order_by(desc(Command.created_at)).limit(20))
    return [{"id": c.id, "type": c.type, "payload": c.payload, "status": c.status,
             "created_at": c.created_at.isoformat() + "Z"} for c in rows]


@router.post("/commands/{command_id}/ack", status_code=status.HTTP_204_NO_CONTENT)
def ack_command(command_id: str, device: Device = Depends(get_current_device), db: Session = Depends(get_db)):
    cmd = db.get(Command, command_id)
    if cmd is None or cmd.device_id != device.id:  # không cho thiết bị ack lệnh của máy khác
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy.")
    if cmd.status != "acked":
        cmd.status, cmd.acked_at = "acked", utcnow()
        db.commit()
