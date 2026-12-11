"""Xác thực thiết bị (agent): token Bearer ngẫu nhiên, lưu băm SHA-256, gắn với device_id, có thu hồi."""
import secrets
from datetime import timedelta, datetime

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.db import get_db, utcnow
from app.models.device import Device, DeviceToken
from app.security.deps import hash_token

_bearer = HTTPBearer(auto_error=False)


def _iso(dt: datetime) -> str:
    return dt.isoformat() + "Z"


def issue_token_pair(db: Session, device_id: str) -> dict: #Gen access va refresh token
    now = utcnow()
    access, refresh = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    a_exp = now + timedelta(minutes=settings.access_token_ttl_min)
    r_exp = now + timedelta(days=settings.refresh_token_ttl_days)
    db.add(DeviceToken(device_id=device_id, token_hash=hash_token(access), kind="access", expires_at=a_exp))
    db.add(DeviceToken(device_id=device_id, token_hash=hash_token(refresh), kind="refresh", expires_at=r_exp))
    return {
        "access_token": access,
        "access_expires_at": _iso(a_exp),
        "refresh_token": refresh,
        "refresh_expires_at": _iso(r_exp),
    }


def authenticate_device_token(db: Session, token: str, kind: str = "access") -> tuple[Device, DeviceToken] | None: #Get device tu database tuong ung voi access token
    tok = db.scalar(
        select(DeviceToken).where(
            DeviceToken.token_hash == hash_token(token),
            DeviceToken.kind == kind,
            DeviceToken.revoked.is_(False),
            DeviceToken.expires_at > utcnow(),
        )
    )
    if tok is None:
        return None
    device = db.get(Device, tok.device_id)
    if device is None or device.status != "active":
        return None
    return device, tok


def get_current_device( #Authenticate device xem co hop le hay ko
    creds: HTTPAuthorizationCredentials | None = Depends(_bearer), db: Session = Depends(get_db)
) -> Device:
    if creds is None or creds.scheme.lower() != "bearer":
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Thiếu token thiết bị.", headers={"WWW-Authenticate": "Bearer"})
    foundDevice = authenticate_device_token(db, creds.credentials)
    if foundDevice is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Token thiết bị không hợp lệ hoặc đã hết hạn.",
                            headers={"WWW-Authenticate": "Bearer"})
    return foundDevice[0]
