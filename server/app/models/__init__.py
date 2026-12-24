"""Đăng ký toàn bộ ORM models vào SQLAlchemy Base.metadata."""
from app.models.audit import AuditLog
from app.models.child import Child
from app.models.command import ChildRequest, Command
from app.models.device import Device, DeviceToken, EnrollCode
from app.models.event import Event
from app.models.policy import Policy
from app.models.task import RewardTask
from app.models.user import AuthSession, Role, User

__all__ = [
    "AuditLog",
    "AuthSession",
    "Child",
    "ChildRequest",
    "Command",
    "Device",
    "DeviceToken",
    "EnrollCode",
    "Event",
    "Policy",
    "RewardTask",
    "Role",
    "User",
]
