import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base, utcnow


def _uuid() -> str:
    return uuid.uuid4().hex


class Device(Base):
    """1 trẻ : m thiết bị. parent_id lặp lại có chủ đích để lọc quyền sở hữu ngay ở tầng truy vấn (chống IDOR)."""

    __tablename__ = "devices"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    child_id: Mapped[str] = mapped_column(ForeignKey("children.id", ondelete="CASCADE"), index=True)
    parent_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(80))
    fingerprint_hash: Mapped[str] = mapped_column(String(64), index=True)  # SHA-256, không lưu fingerprint gốc
    status: Mapped[str] = mapped_column(String(10), default="active")      # active | revoked
    enrolled_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    consent_by: Mapped[str] = mapped_column(String(32))                    # phụ huynh tạo mã ghép = người đồng ý 
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_policy_version: Mapped[int] = mapped_column(Integer, default=0)
    used_today_sec: Mapped[int] = mapped_column(Integer, default=0)
    locked: Mapped[bool] = mapped_column(Boolean, default=False)
    tray_visible: Mapped[bool] = mapped_column(Boolean, default=True)
    monitoring_paused_reason: Mapped[str | None] = mapped_column(String(64), nullable=True)
    agent_version: Mapped[str | None] = mapped_column(String(20), nullable=True)
    clock_skew_sec: Mapped[int | None] = mapped_column(Integer, nullable=True)


class DeviceToken(Base):
    __tablename__ = "device_tokens"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    device_id: Mapped[str] = mapped_column(ForeignKey("devices.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    kind: Mapped[str] = mapped_column(String(10))   # access | refresh
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    revoked: Mapped[bool] = mapped_column(Boolean, default=False)  # danh sách thu hồi khi gỡ thiết bị / xoay refresh


class EnrollCode(Base):
    __tablename__ = "enroll_codes"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    parent_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    child_id: Mapped[str] = mapped_column(ForeignKey("children.id", ondelete="CASCADE"), index=True)
    code_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    used_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
