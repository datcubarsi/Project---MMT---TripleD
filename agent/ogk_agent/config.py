"""Cấu hình trung tâm cho OGK Agent (đọc từ biến môi trường và file config cục bộ)."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path


def _default_data_dir() -> Path:
    env_dir = os.getenv("OGK_AGENT_DATA_DIR")
    if env_dir:
        return Path(env_dir)
    program_data = os.getenv("PROGRAMDATA")
    if os.name == "nt" and program_data:
        candidate = Path(program_data) / "OGKAgent"
        try:
            candidate.mkdir(parents=True, exist_ok=True)
            test_file = candidate / ".write_test"
            test_file.write_text("ok", encoding="utf-8")
            test_file.unlink(missing_ok=True)
            return candidate
        except OSError:
            pass
    local_app = os.getenv("LOCALAPPDATA")
    if local_app:
        return Path(local_app) / "OGKAgent"
    return Path.home() / ".ogk_agent"


def _find_data_file(filename: str) -> Path | None:
    """Tìm file dữ liệu (categories.csv / doh_endpoints.txt) trong gói agent hoặc thư mục server."""
    pkg_dir = Path(__file__).resolve().parent
    candidates = [
        pkg_dir / "data" / filename,
        pkg_dir.parent / "data" / filename,
        pkg_dir.parents[1] / "server" / "app" / "data" / filename,
    ]
    for path in candidates:
        if path.is_file():
            return path
    return None


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


@dataclass
class AgentConfig:
    server_url: str = "http://127.0.0.1:8000"
    data_dir: Path = field(default_factory=_default_data_dir)
    tls_pins: tuple[str, ...] = ()
    verify_tls: bool = True

    # DNS Proxy
    dns_host: str = "127.0.0.1"
    dns_port: int = 53
    upstream_dns: tuple[str, ...] = ("8.8.8.8", "1.1.1.1")
    configure_system_dns: bool = False  # Bật True khi chạy quyền Admin ở môi trường thật
    enforce_dns_guard: bool = True      # Bật Firewall chặn 53/853/DoH bootstrap & Watchdog chống đổi sang 8.8.8.8 (F2)
    enable_dns_proxy: bool = True
    safesearch_enabled: bool = True
    block_doh: bool = True

    # HTTP/HTTPS Proxy cục bộ tùy chọn để lọc theo đường dẫn (F2 - Có thì tốt)
    enable_http_proxy: bool = False
    http_proxy_port: int = 8080
    blocked_url_paths: tuple[str, ...] = ()

    # Đồng bộ
    heartbeat_interval_sec: int = 60
    event_flush_interval_sec: int = 15
    events_max_batch: int = 500
    events_max_queue: int = 10000
    ws_ping_interval_sec: int = 25

    # Thực thi
    quota_tick_sec: int = 1
    idle_threshold_sec: int = 300       # 5 phút không thao tác -> dừng đếm thời gian sử dụng thực (F1)
    quota_lock_grace_sec: int = 60      # 60 giây ân hạn để trẻ lưu bài khi hết giờ (F1)
    grace_period_sec: int = 60          # 60 giây ân hạn để trẻ lưu bài trước khi khóa khi hết quota (F1)
    app_scan_interval_sec: float = 2.5
    enforce_os_lock: bool = False       # Bật True để gọi LockWorkStation() thật trên Windows
    enforce_app_kill: bool = True
    lock_system_dns: bool = False       # Bật True để tự kiểm tra chống đổi DNS thủ công & chặn port 53 ngoài
    enforce_restricted_acl: bool = False
    show_block_dialog: bool = True      # Hiển thị cửa sổ giải thích lý do khi chặn ứng dụng, không im lặng (F2)
    require_tray_watchdog: bool = False # Bật True để tự tạm dừng giám sát khi mất icon / mất tín hiệu Tray
    tray_watchdog_timeout_sec: float = 15.0  # Ngưỡng mất tín hiệu Tray (giây) trước khi tự tạm dừng giám sát

    # Local IPC cho Tray UI (Session 1 <-> Service Session 0)
    ipc_host: str = "127.0.0.1"
    ipc_port: int = 47831

    # Dữ liệu lọc web
    categories_csv: Path | None = None
    doh_endpoints_txt: Path | None = None

    @property
    def db_path(self) -> Path:
        return self.data_dir / "agent_cache.db"

    @property
    def credentials_path(self) -> Path:
        return self.data_dir / "credentials.dpapi"

    @property
    def config_file_path(self) -> Path:
        return self.data_dir / "config.json"

    @property
    def ws_url(self) -> str:
        base = self.server_url.rstrip("/")
        if base.startswith("https://"):
            return "wss://" + base[len("https://"):] + "/ws/device"
        if base.startswith("http://"):
            return "ws://" + base[len("http://"):] + "/ws/device"
        return base + "/ws/device"

    def save_overrides(self) -> None:
        """Lưu cấu hình cơ bản (server_url, tls_pins) để Windows Service tự đọc khi khởi động lại."""
        self.data_dir.mkdir(parents=True, exist_ok=True)
        payload = {
            "server_url": self.server_url,
            "tls_pins": list(self.tls_pins),
            "dns_port": self.dns_port,
            "ipc_port": self.ipc_port,
            "configure_system_dns": self.configure_system_dns,
            "enforce_os_lock": self.enforce_os_lock,
        }
        tmp = self.config_file_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.config_file_path)


def load_config(data_dir: Path | str | None = None, server_url: str | None = None) -> AgentConfig:
    resolved_dir = Path(data_dir) if data_dir else _default_data_dir()
    resolved_dir.mkdir(parents=True, exist_ok=True)

    saved: dict = {}
    cfg_file = resolved_dir / "config.json"
    if cfg_file.is_file():
        try:
            saved = json.loads(cfg_file.read_text(encoding="utf-8"))
        except Exception:
            saved = {}

    raw_pins = os.getenv("OGK_TLS_PINS", "")
    pins = tuple(p.strip() for p in raw_pins.split(",") if p.strip()) if raw_pins else tuple(saved.get("tls_pins", ()))

    raw_upstream = os.getenv("OGK_UPSTREAM_DNS", "8.8.8.8,1.1.1.1")
    upstream = tuple(ip.strip() for ip in raw_upstream.split(",") if ip.strip()) or ("8.8.8.8", "1.1.1.1")

    url = server_url or os.getenv("OGK_SERVER_URL") or saved.get("server_url") or "http://127.0.0.1:8000"

    cat_env = os.getenv("OGK_CATEGORIES_CSV")
    doh_env = os.getenv("OGK_DOH_ENDPOINTS_TXT")

    raw_paths = os.getenv("OGK_BLOCKED_URL_PATHS", "")
    blocked_paths = tuple(p.strip() for p in raw_paths.split(",") if p.strip())

    return AgentConfig(
        server_url=url.rstrip("/"),
        data_dir=resolved_dir,
        tls_pins=pins,
        verify_tls=_env_bool("OGK_VERIFY_TLS", True),
        dns_host=os.getenv("OGK_DNS_HOST", "127.0.0.1"),
        dns_port=int(os.getenv("OGK_DNS_PORT", str(saved.get("dns_port", 53)))),
        upstream_dns=upstream,
        configure_system_dns=_env_bool("OGK_CONFIGURE_SYSTEM_DNS", bool(saved.get("configure_system_dns", False))),
        enforce_dns_guard=_env_bool("OGK_ENFORCE_DNS_GUARD", True),
        enable_dns_proxy=_env_bool("OGK_ENABLE_DNS_PROXY", True),
        safesearch_enabled=_env_bool("OGK_SAFESEARCH", True),
        block_doh=_env_bool("OGK_BLOCK_DOH", True),
        enable_http_proxy=_env_bool("OGK_ENABLE_HTTP_PROXY", False),
        http_proxy_port=int(os.getenv("OGK_HTTP_PROXY_PORT", "8080")),
        blocked_url_paths=blocked_paths,
        heartbeat_interval_sec=int(os.getenv("OGK_HEARTBEAT_INTERVAL", "60")),
        event_flush_interval_sec=int(os.getenv("OGK_EVENT_FLUSH_INTERVAL", "15")),
        events_max_batch=int(os.getenv("OGK_EVENTS_MAX_BATCH", "500")),
        events_max_queue=int(os.getenv("OGK_EVENTS_MAX_QUEUE", "10000")),
        ws_ping_interval_sec=int(os.getenv("OGK_WS_PING_INTERVAL", "25")),
        quota_tick_sec=int(os.getenv("OGK_QUOTA_TICK_SEC", "1")),
        idle_threshold_sec=int(os.getenv("OGK_IDLE_THRESHOLD_SEC", "300")),
        quota_lock_grace_sec=int(os.getenv("OGK_LOCK_GRACE_SEC", os.getenv("OGK_GRACE_PERIOD_SEC", "60"))),
        grace_period_sec=int(os.getenv("OGK_GRACE_PERIOD_SEC", os.getenv("OGK_LOCK_GRACE_SEC", "60"))),
        app_scan_interval_sec=float(os.getenv("OGK_APP_SCAN_INTERVAL", "2.5")),
        enforce_os_lock=_env_bool("OGK_ENFORCE_OS_LOCK", bool(saved.get("enforce_os_lock", False))),
        enforce_app_kill=_env_bool("OGK_ENFORCE_APP_KILL", True),
        lock_system_dns=_env_bool("OGK_LOCK_SYSTEM_DNS", False),
        enforce_restricted_acl=_env_bool("OGK_ENFORCE_ACL", False),
        show_block_dialog=_env_bool("OGK_SHOW_BLOCK_DIALOG", True),
        require_tray_watchdog=_env_bool("OGK_REQUIRE_TRAY", False),
        tray_watchdog_timeout_sec=float(os.getenv("OGK_TRAY_WATCHDOG_TIMEOUT_SEC", "15")),
        ipc_host=os.getenv("OGK_IPC_HOST", "127.0.0.1"),
        ipc_port=int(os.getenv("OGK_IPC_PORT", str(saved.get("ipc_port", 47831)))),
        categories_csv=Path(cat_env) if cat_env else _find_data_file("categories.csv"),
        doh_endpoints_txt=Path(doh_env) if doh_env else _find_data_file("doh_endpoints.txt"),
    )
