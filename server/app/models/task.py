import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base, utcnow
from app.security.crypto import EncryptedString


def _uuid() -> str:
    return uuid.uuid4().hex


class RewardTask(Base):
    """Nhiệm vụ thưởng giờ do phụ huynh giao cho trẻ (F1).

    Trạng thái: assigned -> completed_pending -> rewarded | rejected (có thể nộp lại).
    """

    __tablename__ = "reward_tasks"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    child_id: Mapped[str] = mapped_column(ForeignKey("children.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(EncryptedString)
    reward_minutes: Mapped[int] = mapped_column(Integer, default=15)
    status: Mapped[str] = mapped_column(String(20), default="assigned")  # assigned | completed_pending | rewarded | rejected
    child_note: Mapped[str | None] = mapped_column(EncryptedString, nullable=True)
    created_by: Mapped[str] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    decided_by: Mapped[str | None] = mapped_column(String(32), nullable=True)
