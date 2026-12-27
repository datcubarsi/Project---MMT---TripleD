"""Tiếng nói của trẻ (NT3): 'Xin thêm giờ' và 'Em nghĩ trang này bị chặn nhầm'.
Mọi yêu cầu đều được ghi nhận và có phản hồi (duyệt/từ chối) từ phụ huynh."""
import re
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session

from app.api.commands import create_and_push
from app.api.policy import notify_policy_changed
from app.config import settings
from app.db import get_db, utcnow
from app.models.command import ChildRequest
from app.models.device import Device
from app.models.user import User
from app.security.deps import client_ip, require_csrf, require_role
from app.security.devices_auth import get_current_device
from app.security.ownership import child_for_reader, child_for_parent
from app.services.audit import write_audit
from app.services.policy_service import (
    apply_policy, get_or_create_policy, reconcile_domain_lists, verify_and_audit_policy,
)

router = APIRouter(prefix="/requests", tags=["requests"])

_HOST = re.compile(r"^[a-z0-9]([a-z0-9.\-]{0,251}[a-z0-9])?$")


class RequestIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["more_time", "false_block"]
    subject: str | None = Field(None, max_length=253)   # false_block: tên miền bị chặn nhầm
    minutes: int | None = Field(None, ge=5, le=120)     # more_time: số phút xin thêm
    message: str | None = Field(None, max_length=200)


class DecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["approve", "deny"]
    note: str | None = Field(None, max_length=200)


def _out(r: ChildRequest) -> dict:
    return {"id": r.id, "type": r.type, "subject": r.subject, "minutes": r.minutes, "message": r.message,
            "status": r.status, "decision_note": r.decision_note,
            "created_at": r.created_at.isoformat() + "Z",
            "decided_at": r.decided_at.isoformat() + "Z" if r.decided_at else None}


@router.post("", status_code=status.HTTP_201_CREATED)
def create_request(body: RequestIn, request: Request, device: Device = Depends(get_current_device),
                   db: Session = Depends(get_db)):
    subject = None
    if body.type == "false_block":
        subject = (body.subject or "").strip().lower().rstrip(".")
        if not _HOST.match(subject):
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Cần tên miền hợp lệ (không phải URL đầy đủ).")
    pending = db.scalar(select(func.count()).select_from(ChildRequest).where(
        ChildRequest.device_id == device.id, ChildRequest.status == "pending"))
    if pending >= settings.max_pending_requests_per_device:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Em đã gửi nhiều yêu cầu đang chờ, hãy đợi bố/mẹ trả lời nhé.")
    req = ChildRequest(child_id=device.child_id, device_id=device.id, type=body.type, subject=subject,
                       minutes=(body.minutes or 15) if body.type == "more_time" else None, message=body.message)
    db.add(req)
    db.flush()
    write_audit(db, action="request.create", ip=client_ip(request), target=f"child:{device.child_id}",
                new={"request_id": req.id, "type": req.type, "subject": subject})
    db.commit()
    return _out(req)


@router.get("/mine")
def my_requests(device: Device = Depends(get_current_device), db: Session = Depends(get_db)):
    """Agent hỏi kết quả để hiển thị phản hồi cho trẻ."""
    rows = db.scalars(select(ChildRequest).where(ChildRequest.device_id == device.id)
                      .order_by(desc(ChildRequest.created_at)).limit(20))
    return [_out(r) for r in rows]


@router.get("")
def list_requests(child_id: str, status_filter: Literal["pending", "approved", "denied"] | None = None,
                  user: User = Depends(require_role("parent", "child-view")), db: Session = Depends(get_db)):
    child = child_for_reader(db, user, child_id)
    q = select(ChildRequest).where(ChildRequest.child_id == child.id)
    if status_filter:
        q = q.where(ChildRequest.status == status_filter)
    return [_out(r) for r in db.scalars(q.order_by(desc(ChildRequest.created_at)).limit(100))]


@router.post("/{request_id}/decide", dependencies=[Depends(require_csrf)])
def decide(request_id: str, body: DecisionIn, request: Request, user: User = Depends(require_role("parent")),
           db: Session = Depends(get_db)):
    req = db.get(ChildRequest, request_id)
    if req is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy.")
    child = child_for_parent(db, user, req.child_id)  # 404 nếu không phải con của phụ huynh này
    if req.status != "pending":
        raise HTTPException(status.HTTP_409_CONFLICT, "Yêu cầu này đã được xử lý.")

    req.status = "approved" if body.decision == "approve" else "denied"
    req.decided_at, req.decided_by, req.decision_note = utcnow(), user.id, body.note
    effect, pushed_policy_version = {}, None

    if body.decision == "approve":
        if req.type == "more_time":
            device = db.get(Device, req.device_id)
            if device is not None and device.status == "active":
                cmd, pushed = create_and_push(db, device, "add_time", {"minutes": req.minutes or 15}, user.id)
                effect = {"command_id": cmd.id, "minutes": req.minutes or 15, "pushed": pushed}
        else:  # false_block: gỡ khỏi danh sách chặn và thêm vào danh sách cho phép
            pol_cur = get_or_create_policy(db, child.id)
            check = verify_and_audit_policy(db, pol_cur, ip=client_ip(request), actor_id=user.id, source="api.requests.decide")
            data = dict(check.valid_data)
            subj = (req.subject or "").strip().lower().rstrip(".")
            if subj:
                data["allowed_domains"] = sorted(set(data.get("allowed_domains") or []) | {subj})
            data = reconcile_domain_lists(data, prefer="allow")
            old, pol = apply_policy(db, child.id, data, user.id, ip=client_ip(request), source="api.requests.decide")
            write_audit(db, action="policy.update", ip=client_ip(request), actor_id=user.id,
                        target=f"child:{child.id}", old=old, new=data)
            effect, pushed_policy_version = {"allowed_domain": req.subject}, pol.version

    write_audit(db, action="request.decided", ip=client_ip(request), actor_id=user.id, target=f"child:{child.id}",
                new={"request_id": req.id, "decision": body.decision, "type": req.type, "subject": req.subject, **effect})
    db.commit()
    if pushed_policy_version is not None:
        notify_policy_changed(db, child.id, pushed_policy_version)
    return _out(req)
