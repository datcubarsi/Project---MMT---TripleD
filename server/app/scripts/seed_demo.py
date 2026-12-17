"""Tạo dữ liệu mẫu trong SQLite để chạy thử Dashboard + Backend khi chưa có OGK-Agent.

Cách chạy (từ thư mục server/):
    python -m app.scripts.seed_demo
"""
from __future__ import annotations

import hashlib
import sys
from datetime import timedelta
from pathlib import Path

SERVER_DIR = Path(__file__).resolve().parents[2]
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

from sqlalchemy import select

import app.models.audit  # noqa: F401
import app.models.child  # noqa: F401
import app.models.command  # noqa: F401
import app.models.device  # noqa: F401
import app.models.event  # noqa: F401
import app.models.policy  # noqa: F401
import app.models.user  # noqa: F401
from app.db import Base, SessionLocal, engine, utcnow
from app.models.child import Child
from app.models.command import ChildRequest
from app.models.device import Device
from app.models.event import Event
from app.models.user import Role, User
from app.security.passwords import hash_password
from app.services.audit import write_audit
from app.services.policy_service import get_or_create_policy


def seed() -> None:
    Base.metadata.create_all(engine)
    now = utcnow()

    with SessionLocal() as db:
        parent = db.scalar(select(User).where(User.email == "parent@openpact.app"))
        if parent is not None:
            print("Dữ liệu demo đã tồn tại (parent@openpact.app). Bỏ qua.")
            return

        parent = User(
            email="parent@openpact.app",
            full_name="Gia đình Anh Minh",
            password_hash=hash_password("OpenPact@2026-Demo"),
            role=Role.parent.value,
        )
        db.add(parent)
        db.flush()

        khoi = Child(parent_id=parent.id, display_name="Minh Khôi")
        han = Child(parent_id=parent.id, display_name="Gia Hân")
        db.add_all([khoi, han])
        db.flush()

        pol_khoi = get_or_create_policy(db, khoi.id)
        get_or_create_policy(db, han.id)

        khoi_view = User(
            email="khoi@openpact.app",
            full_name="Minh Khôi",
            password_hash=hash_password("KhoiView@2026-Demo"),
            role=Role.child_view.value,
            child_id=khoi.id,
        )
        db.add(khoi_view)

        dev_khoi = Device(
            child_id=khoi.id,
            parent_id=parent.id,
            name="PC Phòng học (Mô phỏng)",
            fingerprint_hash=hashlib.sha256(b"demo-device-khoi").hexdigest(),
            status="active",
            consent_by=parent.id,
            last_seen_at=now - timedelta(minutes=2),
            last_policy_version=pol_khoi.version,
            used_today_sec=3900,
            locked=False,
            agent_version="0.1.0-demo",
            clock_skew_sec=0,
        )
        dev_han = Device(
            child_id=han.id,
            parent_id=parent.id,
            name="Laptop Học tập (Mô phỏng)",
            fingerprint_hash=hashlib.sha256(b"demo-device-han").hexdigest(),
            status="active",
            consent_by=parent.id,
            last_seen_at=now - timedelta(minutes=15),
            last_policy_version=1,
            used_today_sec=2100,
            locked=False,
            agent_version="0.1.0-demo",
            clock_skew_sec=0,
        )
        db.add_all([dev_khoi, dev_han])
        db.flush()

        sample_events = []
        apps = [("chrome.exe", 1800), ("code.exe", 1500), ("scratch.exe", 1200), ("roblox.exe", 900)]
        domains = ["olm.vn", "khanacademy.org", "wikipedia.org", "youtubekids.com", "roblox.com"]
        idx = 1
        for day_offset in range(7):
            ts_base = now - timedelta(days=day_offset, hours=2)
            for app_name, dur in apps[: 3 if day_offset % 2 else 4]:
                sample_events.append(
                    Event(
                        event_id=f"demo-evt-{idx:04d}",
                        ts=ts_base,
                        device_id=dev_khoi.id,
                        child_id=khoi.id,
                        type="app_stop",
                        subject=app_name,
                        duration_sec=dur,
                        policy_id=f"v{pol_khoi.version}",
                    )
                )
                idx += 1
            for dom in domains:
                sample_events.append(
                    Event(
                        event_id=f"demo-evt-{idx:04d}",
                        ts=ts_base + timedelta(minutes=10),
                        device_id=dev_khoi.id,
                        child_id=khoi.id,
                        type="domain_query",
                        subject=dom,
                        duration_sec=0,
                        policy_id=f"v{pol_khoi.version}",
                    )
                )
                idx += 1
            sample_events.append(
                Event(
                    event_id=f"demo-evt-{idx:04d}",
                    ts=ts_base + timedelta(minutes=20),
                    device_id=dev_khoi.id,
                    child_id=khoi.id,
                    type="blocked_domain",
                    subject="tiktok.com",
                    duration_sec=0,
                    policy_id=f"v{pol_khoi.version}",
                )
            )
            idx += 1
        db.add_all(sample_events)

        db.add_all(
            [
                ChildRequest(
                    child_id=khoi.id,
                    device_id=dev_khoi.id,
                    type="more_time",
                    minutes=15,
                    message="Con cần thêm 15 phút để nộp bài tập Toán trên OLM ạ.",
                    status="pending",
                ),
                ChildRequest(
                    child_id=khoi.id,
                    device_id=dev_khoi.id,
                    type="false_block",
                    subject="scratch.mit.edu",
                    message="Trang lập trình Scratch bị chặn khi con làm bài tin học.",
                    status="pending",
                ),
            ]
        )

        write_audit(
            db,
            action="device.enroll",
            ip="127.0.0.1",
            actor_id=parent.id,
            target=f"child:{khoi.id}",
            new={"device_id": dev_khoi.id, "device_name": dev_khoi.name},
        )
        write_audit(
            db,
            action="policy.update",
            ip="127.0.0.1",
            actor_id=parent.id,
            target=f"child:{khoi.id}",
            new={"version": pol_khoi.version},
        )

        db.commit()
        print("Đã tạo xong dữ liệu demo trong SQLite:")
        print("  - Phụ huynh : parent@openpact.app / OpenPact@2026-Demo")
        print("  - Child-View: khoi@openpact.app   / KhoiView@2026-Demo")


if __name__ == "__main__":
    seed()
