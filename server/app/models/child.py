import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base, utcnow
from app.security.crypto import EncryptedString


VALID_AGE_GROUPS = ("6-8", "9-11", "12-14", "15-17")
DEFAULT_AGE_GROUP = "9-11"


class Child(Base):
    """1 phụ huynh : n trẻ. Chỉ lưu biệt danh (mã hóa), không lưu họ tên thật, ngày sinh hay ảnh (NT2)."""

    __tablename__ = "children"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=lambda: uuid.uuid4().hex)
    parent_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    display_name: Mapped[str] = mapped_column(EncryptedString)
    age_group: Mapped[str] = mapped_column(String(16), nullable=False, default=DEFAULT_AGE_GROUP, server_default=DEFAULT_AGE_GROUP)
    paused_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    data_purged_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
