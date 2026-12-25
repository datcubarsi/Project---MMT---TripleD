from datetime import datetime

from sqlalchemy import JSON, DateTime, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base, utcnow
from app.security.crypto import EncryptedString


class Policy(Base):
    __tablename__ = "policies"

    child_id: Mapped[str] = mapped_column(ForeignKey("children.id", ondelete="CASCADE"), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    data: Mapped[dict] = mapped_column(JSON)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_by: Mapped[str | None] = mapped_column(String(32), nullable=True)
    # Chữ ký HMAC-SHA256 phía server để phát hiện chỉnh sửa trực tiếp trong DB
    signature: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # Bản chụp chính sách hợp lệ đã ký gần nhất (mã hóa AES-GCM) để khôi phục hiển thị & đối chiếu audit
    signed_snapshot: Mapped[str | None] = mapped_column(EncryptedString, nullable=True)
    tamper_detected_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    tamper_signature_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
