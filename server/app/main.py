from fastapi import FastAPI

from app.api import auth
from app.db import Base, engine
import app.models  # noqa: F401  (đăng ký bảng vào metadata)

Base.metadata.create_all(engine)  # giai đoạn đầu; về sau thay bằng Alembic migration

app = FastAPI(title="OGK-Server")
app.include_router(auth.router)
