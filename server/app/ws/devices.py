"""WebSocket cho agent: nhận lệnh khẩn, thông báo đổi chính sách. Xác thực bằng header Authorization: Bearer <access_token>
(không dùng query string vì token sẽ lọt vào log)."""
from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import select

from app.api.commands import command_message
from app.config import settings
from app.db import SessionLocal, utcnow
from app.models.command import Command
from app.security.devices_auth import authenticate_device_token
from app.services.ws_manager import manager
from datetime import timedelta

router = APIRouter()


def _auth(token: str) -> str | None:
    with SessionLocal() as db:
        found = authenticate_device_token(db, token)
        return found[0].id if found else None


def _pending(device_id: str) -> list[dict]:
    with SessionLocal() as db:
        now = utcnow()
        cmds = db.scalars(select(Command).where(
            Command.device_id == device_id, Command.status.in_(("pending", "delivered")),
            Command.created_at > now - timedelta(minutes=settings.command_ttl_min)).order_by(Command.created_at)).all()
        for c in cmds:
            if c.delivered_at is None:
                c.status, c.delivered_at = "delivered", now
        db.commit()
        return [command_message(c) for c in cmds]


def _ack(device_id: str, command_id: str) -> None:
    with SessionLocal() as db:
        cmd = db.get(Command, command_id)
        if cmd is not None and cmd.device_id == device_id and cmd.status != "acked":
            cmd.status, cmd.acked_at = "acked", utcnow()
            db.commit()


@router.websocket("/ws/device")
async def device_socket(ws: WebSocket):
    header = ws.headers.get("authorization", "")
    token = header[7:] if header.lower().startswith("bearer ") else ""
    device_id = await run_in_threadpool(_auth, token) if token else None
    if device_id is None:
        await ws.close(code=1008)  # policy violation -> từ chối bắt tay
        return

    await ws.accept()
    await manager.connect(device_id, ws)
    try:
        for msg in await run_in_threadpool(_pending, device_id):  # lệnh đã xếp hàng trong lúc agent offline
            await ws.send_json(msg)
        while True:
            try:
                msg = await ws.receive_json()
            except ValueError:
                continue
            if not isinstance(msg, dict):
                continue
            if msg.get("type") == "ack" and isinstance(msg.get("command_id"), str):
                await run_in_threadpool(_ack, device_id, msg["command_id"])
            elif msg.get("type") == "ping":
                await ws.send_json({"type": "pong"})
    except WebSocketDisconnect:
        pass
    finally:
        manager.disconnect(device_id, ws)
