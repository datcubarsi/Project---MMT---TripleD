"""Cấu hình dùng chung cho toàn bộ test suite (unit + integration).

Thiết lập biến môi trường DB tạm TRƯỚC KHI import `app.db` để không bao giờ
đụng vào file `server/openpact.db` thật.
"""
from __future__ import annotations

import os
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Iterator

# Đảm bảo import được cả `app` (server/) và `ogk_agent` (agent/) dù chạy pytest từ thư mục nào
ROOT_DIR = Path(__file__).resolve().parents[1]
SERVER_DIR = ROOT_DIR / "server"
AGENT_DIR = ROOT_DIR / "agent"
for p in (str(SERVER_DIR), str(AGENT_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

# Cô lập DB test trong thư mục tạm trước khi bất kỳ module server nào được nạp
_TEST_TMP_DIR = Path(tempfile.mkdtemp(prefix="ogk_pytest_"))
_TEST_DB_PATH = _TEST_TMP_DIR / "test_openpact.db"
os.environ["OGK_DATABASE_URL"] = f"sqlite:///{_TEST_DB_PATH.as_posix()}"
os.environ["OGK_COOKIE_SECURE"] = "false"
os.environ["OGK_MASTER_KEY"] = "ogk-pytest-master-key-do-not-use-in-prod-32bytes"
os.environ["OGK_RETENTION_DAYS"] = "90"

import pytest  # noqa: E402
import uvicorn  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from sqlalchemy import text  # noqa: E402

import app.models  # noqa: E402, F401
from app.db import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.security import rate_limit  # noqa: E402
from ogk_agent.config import AgentConfig  # noqa: E402

Base.metadata.create_all(bind=engine)


@pytest.fixture(autouse=True)
def reset_db_and_rate_limits() -> Iterator[None]:
    """Làm sạch toàn bộ bảng SQLite và bộ đếm rate-limit trước mỗi test."""
    rate_limit.reset()
    with engine.begin() as conn:
        conn.execute(text("PRAGMA foreign_keys = OFF"))
        for table_name in Base.metadata.tables:
            conn.execute(text(f'DELETE FROM "{table_name}"'))
        conn.execute(text("PRAGMA foreign_keys = ON"))
    yield
    rate_limit.reset()


@pytest.fixture()
def db_session():
    with SessionLocal() as db:
        yield db


@pytest.fixture()
def client() -> Iterator[TestClient]:
    with TestClient(app) as tc:
        yield tc


def _register_and_login(tc: TestClient, email: str, password: str, full_name: str = "Phụ huynh Test") -> dict:
    reg = tc.post("/auth/register", json={"email": email, "full_name": full_name, "password": password})
    assert reg.status_code == 201, reg.text
    login = tc.post("/auth/login", json={"email": email, "password": password})
    assert login.status_code == 200, login.text
    data = login.json()
    tc.headers.update({"X-CSRF-Token": data["csrf_token"]})
    return data


@pytest.fixture()
def parent_client(client: TestClient) -> TestClient:
    """TestClient đã đăng ký và đăng nhập với vai trò `parent`, gắn sẵn CSRF token."""
    _register_and_login(client, "parent1@openpact.app", "StrongPass#2026!", "Gia đình Test")
    return client


def find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture()
def live_server() -> Iterator[str]:
    """Chạy OGK-Server thật bằng Uvicorn trên cổng loopback ngẫu nhiên cho test tích hợp HTTP + WebSocket."""
    port = find_free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    server.install_signal_handlers = lambda: None  # tránh ghi đè signal handler trong pytest

    thread = threading.Thread(target=server.run, name="ogk-test-uvicorn", daemon=True)
    thread.start()

    deadline = time.monotonic() + 10.0
    while not server.started and time.monotonic() < deadline:
        if not thread.is_alive():
            raise RuntimeError("Uvicorn test server exited prematurely")
        time.sleep(0.05)
    if not server.started:
        server.should_exit = True
        thread.join(timeout=3.0)
        raise RuntimeError("Timed out waiting for Uvicorn test server to start")

    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=5.0)


@pytest.fixture()
def make_agent_config(tmp_path: Path):
    """Tạo AgentConfig cô lập trong `tmp_path` cho từng test."""
    def _factory(server_url: str = "http://127.0.0.1:8000", **overrides) -> AgentConfig:
        data_dir = tmp_path / "agent_data"
        data_dir.mkdir(parents=True, exist_ok=True)
        defaults = dict(
            server_url=server_url,
            data_dir=data_dir,
            enable_dns_proxy=False,
            configure_system_dns=False,
            enforce_os_lock=False,
            enforce_app_kill=False,
            show_block_dialog=False,
            categories_csv=SERVER_DIR / "app" / "data" / "categories.csv",
            doh_endpoints_txt=SERVER_DIR / "app" / "data" / "doh_endpoints.txt",
        )
        defaults.update(overrides)
        return AgentConfig(**defaults)

    return _factory
