"""Nhiệm vụ thưởng giờ (F1): phụ huynh giao việc, trẻ báo hoàn thành (Web hoặc Agent),
phụ huynh xác nhận -> tự động thưởng phút hôm nay qua lệnh add_time và đẩy WebSocket xuống Agent."""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.api.commands import create_and_push
from app.db import get_db, utcnow
from app.models.device import Device
from app.models.task import RewardTask
from app.models.user import User
from app.security.deps import client_ip, require_csrf, require_role
from app.security.devices_auth import get_current_device
from app.security.ownership import child_for_parent, child_for_reader
from app.services.audit import write_audit
from app.services.ws_manager import push_from_sync

router = APIRouter(prefix="/tasks", tags=["tasks"])


class TaskCreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=2, max_length=160)
    reward_minutes: int = Field(15, ge=5, le=120)


class TaskCompleteIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    child_note: str | None = Field(None, max_length=200)


class TaskDecideIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["approved", "rejected"]


def _out(t: RewardTask) -> dict:
    return {
        "id": t.id,
        "child_id": t.child_id,
        "title": t.title,
        "reward_minutes": t.reward_minutes,
        "status": t.status,
        "child_note": t.child_note,
        "created_at": t.created_at.isoformat() + "Z",
        "completed_at": t.completed_at.isoformat() + "Z" if t.completed_at else None,
        "decided_at": t.decided_at.isoformat() + "Z" if t.decided_at else None,
    }


def notify_tasks_changed(db: Session, child_id: str, event: str, task_payload: dict) -> int:
    """Đẩy thông báo cập nhật nhiệm vụ tới các thiết bị active của trẻ qua WebSocket."""
    ids = db.scalars(
        select(Device.id).where(Device.child_id == child_id, Device.status == "active")
    ).all()
    msg = {"type": "task_updated", "event": event, "task": task_payload}
    return sum(push_from_sync(did, msg) for did in ids)


# ---------- Device (Agent) endpoints ----------


@router.get("/mine")
def my_tasks(device: Device = Depends(get_current_device), db: Session = Depends(get_db)):
    """Agent lấy danh sách nhiệm vụ của trẻ để hiển thị trên ứng dụng Desktop."""
    rows = db.scalars(
        select(RewardTask)
        .where(RewardTask.child_id == device.child_id)
        .order_by(desc(RewardTask.created_at))
        .limit(50)
    ).all()
    return [_out(t) for t in rows]


@router.post("/mine/{task_id}/complete")
def complete_task_from_device(
    task_id: str,
    body: TaskCompleteIn,
    request: Request,
    device: Device = Depends(get_current_device),
    db: Session = Depends(get_db),
):
    """Trẻ bấm 'Con đã hoàn thành!' trực tiếp trên Desktop Agent."""
    task = db.get(RewardTask, task_id)
    if task is None or task.child_id != device.child_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy nhiệm vụ.")
    if task.status not in ("assigned", "rejected"):
        raise HTTPException(status.HTTP_409_CONFLICT, "Nhiệm vụ này đã được báo hoàn thành hoặc đã thưởng.")

    note = body.child_note.strip() if body.child_note and body.child_note.strip() else None
    task.status = "completed_pending"
    task.child_note = note
    task.completed_at = utcnow()
    write_audit(
        db,
        action="task.complete",
        ip=client_ip(request),
        actor_id=None,
        target=f"child:{device.child_id}",
        new={
            "task_id": task.id,
            "title": task.title,
            "reward_minutes": task.reward_minutes,
            "child_note": note,
            "device_id": device.id,
        },
    )
    db.commit()
    payload = _out(task)
    notify_tasks_changed(db, device.child_id, "completed", payload)
    return payload


# ---------- Web Dashboard endpoints ----------


@router.get("/children/{child_id}")
def list_tasks(
    child_id: str,
    user: User = Depends(require_role("parent", "child-view")),
    db: Session = Depends(get_db),
):
    child = child_for_reader(db, user, child_id)
    rows = db.scalars(
        select(RewardTask)
        .where(RewardTask.child_id == child.id)
        .order_by(desc(RewardTask.created_at))
        .limit(50)
    ).all()
    return [_out(t) for t in rows]


@router.post("/children/{child_id}", status_code=status.HTTP_201_CREATED, dependencies=[Depends(require_csrf)])
def create_task(
    child_id: str,
    body: TaskCreateIn,
    request: Request,
    user: User = Depends(require_role("parent")),
    db: Session = Depends(get_db),
):
    child = child_for_parent(db, user, child_id)
    title = body.title.strip()
    if len(title) < 2:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Tên nhiệm vụ cần ít nhất 2 ký tự.")

    task = RewardTask(
        child_id=child.id,
        title=title,
        reward_minutes=body.reward_minutes,
        status="assigned",
        created_by=user.id,
    )
    db.add(task)
    db.flush()
    write_audit(
        db,
        action="task.create",
        ip=client_ip(request),
        actor_id=user.id,
        target=f"child:{child.id}",
        new={
            "task_id": task.id,
            "title": task.title,
            "reward_minutes": task.reward_minutes,
        },
    )
    db.commit()
    payload = _out(task)
    notified = notify_tasks_changed(db, child.id, "assigned", payload)
    return {**payload, "devices_notified": notified}


@router.post("/{task_id}/complete", dependencies=[Depends(require_csrf)])
def complete_task(
    task_id: str,
    body: TaskCompleteIn,
    request: Request,
    user: User = Depends(require_role("parent", "child-view")),
    db: Session = Depends(get_db),
):
    task = db.get(RewardTask, task_id)
    if task is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy nhiệm vụ.")
    child = child_for_reader(db, user, task.child_id)
    if task.status not in ("assigned", "rejected"):
        raise HTTPException(status.HTTP_409_CONFLICT, "Nhiệm vụ này đã được báo hoàn thành hoặc đã thưởng.")

    note = body.child_note.strip() if body.child_note and body.child_note.strip() else None
    task.status = "completed_pending"
    task.child_note = note
    task.completed_at = utcnow()
    write_audit(
        db,
        action="task.complete",
        ip=client_ip(request),
        actor_id=user.id,
        target=f"child:{child.id}",
        new={
            "task_id": task.id,
            "title": task.title,
            "reward_minutes": task.reward_minutes,
            "child_note": note,
        },
    )
    db.commit()
    payload = _out(task)
    notify_tasks_changed(db, child.id, "completed", payload)
    return payload


@router.post("/{task_id}/decide", dependencies=[Depends(require_csrf)])
def decide_task(
    task_id: str,
    body: TaskDecideIn,
    request: Request,
    user: User = Depends(require_role("parent")),
    db: Session = Depends(get_db),
):
    task = db.get(RewardTask, task_id)
    if task is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy nhiệm vụ.")
    child = child_for_parent(db, user, task.child_id)
    if task.status == "rewarded":
        raise HTTPException(status.HTTP_409_CONFLICT, "Nhiệm vụ này đã được xác nhận thưởng giờ.")

    task.decided_at = utcnow()
    task.decided_by = user.id
    effect: dict = {}

    if body.decision == "approved":
        task.status = "rewarded"
        devices = db.scalars(
            select(Device).where(Device.child_id == child.id, Device.status == "active")
        ).all()
        command_ids: list[str] = []
        pushed_count = 0
        for dev in devices:
            cmd, pushed = create_and_push(db, dev, "add_time", {"minutes": task.reward_minutes}, user.id)
            command_ids.append(cmd.id)
            if pushed:
                pushed_count += 1
        effect = {
            "devices_rewarded": len(devices),
            "pushed": pushed_count > 0 if devices else None,
            "command_ids": command_ids,
        }
        event_name = "rewarded"
    else:
        task.status = "rejected"
        event_name = "rejected"

    write_audit(
        db,
        action="task.decided",
        ip=client_ip(request),
        actor_id=user.id,
        target=f"child:{child.id}",
        new={
            "task_id": task.id,
            "title": task.title,
            "decision": body.decision,
            "reward_minutes": task.reward_minutes,
            **effect,
        },
    )
    db.commit()
    payload = _out(task)
    notify_tasks_changed(db, child.id, event_name, payload)
    return payload


@router.delete("/{task_id}", status_code=status.HTTP_204_NO_CONTENT, dependencies=[Depends(require_csrf)])
def delete_task(
    task_id: str,
    request: Request,
    user: User = Depends(require_role("parent")),
    db: Session = Depends(get_db),
):
    task = db.get(RewardTask, task_id)
    if task is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy nhiệm vụ.")
    child = child_for_parent(db, user, task.child_id)
    snapshot = _out(task)
    write_audit(
        db,
        action="task.delete",
        ip=client_ip(request),
        actor_id=user.id,
        target=f"child:{child.id}",
        old={
            "task_id": task.id,
            "title": task.title,
            "reward_minutes": task.reward_minutes,
            "status": task.status,
        },
    )
    db.delete(task)
    db.commit()
    notify_tasks_changed(db, child.id, "deleted", snapshot)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
