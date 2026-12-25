"""Điểm vào của server: đăng ký router, CORS cho frontend, header bảo mật, phục vụ file tĩnh của dashboard."""
import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles

from sqlalchemy import select, text

import app.models  # noqa: F401  (đăng ký bảng vào metadata)
from app.api import audit, auth, child_requests, children, commands, enroll, events, policy, reports, tasks, web
from app.config import _DEV_KEY, settings
from app.db import Base, SessionLocal, engine
from app.models.policy import Policy
from app.services.policy_service import seal_policy
from app.services.Retention_job import retention_loop
from app.ws import devices as ws_devices

log = logging.getLogger("ogk")

# server/app/main.py -> thư mục gốc dự án là 2 cấp trên server/; dashboard nằm ở <gốc>/dashboard
DASHBOARD_DIR = Path(__file__).resolve().parents[2] / "dashboard"


@asynccontextmanager
async def lifespan(_: FastAPI):
    if settings.master_key == _DEV_KEY:
        log.warning("Đang dùng OGK_MASTER_KEY mặc định (chỉ dành cho dev). Production bắt buộc đặt khóa riêng.")
    Base.metadata.create_all(engine)  # giai đoạn đầu; về sau thay bằng Alembic migration
    with engine.begin() as conn:
        child_cols = {row[1] for row in conn.execute(text("PRAGMA table_info(children)"))}
        if "age_group" not in child_cols:
            conn.execute(text("ALTER TABLE children ADD COLUMN age_group VARCHAR(16) NOT NULL DEFAULT '9-11'"))
        if "paused_until" not in child_cols:
            conn.execute(text("ALTER TABLE children ADD COLUMN paused_until DATETIME"))
        if "data_purged_at" not in child_cols:
            conn.execute(text("ALTER TABLE children ADD COLUMN data_purged_at DATETIME"))
        user_cols = {row[1] for row in conn.execute(text("PRAGMA table_info(users)"))}
        if "totp_secret" not in user_cols:
            conn.execute(text("ALTER TABLE users ADD COLUMN totp_secret TEXT"))
        if "totp_enabled" not in user_cols:
            conn.execute(text("ALTER TABLE users ADD COLUMN totp_enabled BOOLEAN NOT NULL DEFAULT 0"))
        pol_cols = {row[1] for row in conn.execute(text("PRAGMA table_info(policies)"))}
        if "signature" not in pol_cols:
            conn.execute(text("ALTER TABLE policies ADD COLUMN signature VARCHAR(64)"))
        if "signed_snapshot" not in pol_cols:
            conn.execute(text("ALTER TABLE policies ADD COLUMN signed_snapshot TEXT"))
        if "tamper_detected_at" not in pol_cols:
            conn.execute(text("ALTER TABLE policies ADD COLUMN tamper_detected_at DATETIME"))
        if "tamper_signature_hash" not in pol_cols:
            conn.execute(text("ALTER TABLE policies ADD COLUMN tamper_signature_hash VARCHAR(64)"))
        dev_cols = {row[1] for row in conn.execute(text("PRAGMA table_info(devices)"))}
        if "tray_visible" not in dev_cols:
            conn.execute(text("ALTER TABLE devices ADD COLUMN tray_visible BOOLEAN NOT NULL DEFAULT 1"))
        if "monitoring_paused_reason" not in dev_cols:
            conn.execute(text("ALTER TABLE devices ADD COLUMN monitoring_paused_reason VARCHAR(64)"))
    # Ký bù các bản ghi policy cũ (trước khi có cột signature/signed_snapshot)
    with SessionLocal() as db:
        legacy = db.scalars(
            select(Policy).where(Policy.signature.is_(None), Policy.signed_snapshot.is_(None))
        ).all()
        if legacy:
            for pol in legacy:
                if isinstance(pol.data, dict):
                    seal_policy(pol)
            db.commit()
    task = asyncio.create_task(retention_loop())
    try:
        yield
    finally:
        task.cancel()


def create_app() -> FastAPI:
    application = FastAPI(title="OGK-Server", lifespan=lifespan)

    @application.middleware("http")
    async def security_headers(request: Request, call_next):
        resp = await call_next(request)
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("Referrer-Policy", "no-referrer")
        resp.headers.setdefault("Cache-Control", "no-store")  # dữ liệu của trẻ không được cache
        if settings.cookie_secure:
            resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        return resp

    # Thêm SAU middleware ở trên để CORS nằm ngoài cùng (cả phản hồi lỗi cũng có header CORS)
    origins = [o.strip() for o in settings.cors_origins.split(",") if o.strip()]
    application.add_middleware(
        CORSMiddleware,
        allow_origins=origins,            # không dùng "*" vì cần allow_credentials (cookie phiên)
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "X-CSRF-Token", "Authorization"],
    )

    for r in (auth.router, children.router, enroll.router, policy.router, events.router,
              commands.router, child_requests.router, tasks.router, reports.router, audit.router, ws_devices.router, web.router):
        application.include_router(r)

    @application.get("/health", tags=["meta"])
    def health():
        return {"status": "ok"}

    # Nếu đã có thư mục dashboard/static thì phục vụ luôn tại /static (frontend cùng origin, khỏi cần CORS)
    static_dir = DASHBOARD_DIR / "static"
    if static_dir.is_dir():
        application.mount("/static", StaticFiles(directory=static_dir), name="static")

    return application


app = create_app()