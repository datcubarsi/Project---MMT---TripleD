
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):

    # ==========================================
    # 1. APPLICATION
    # ==========================================

    app_name: str = "OpenGuard Kids"
    app_env: str = "development"
    debug: bool = True

    # ==========================================
    # 2. DATABASE
    # ==========================================

    database_url: str = "sqlite:///./openguard.db"

    # ==========================================
    # 3. AUTHENTICATION - PASSWORD
    # ==========================================

    min_password_length: int = Field(default=10, ge=10)
    max_password_length: int = 128

    max_failed_logins: int = 5
    lockout_minutes: int = 15

    # ==========================================
    # 4. AUTHENTICATION - SESSION
    # ==========================================

    session_ttl_hours: int = 12
    session_cookie_name: str = "ogk_session"
    cookie_secure: bool = False

    # ==========================================
    # 5. RATE LIMITING
    # ==========================================

    register_rate: str = "5/minute"
    login_rate: str = "5/minute"

    # ==========================================
    # 6. SECURITY - PASSWORD & POLICY
    # ==========================================

    policy_signing_secret: str = ""

    # ==========================================
    # 7. WINDOWS SERVICE
    # ==========================================

    service_name: str = "OpenGuardKids"
    service_display_name: str = "OpenGuard Kids Service"

    # ==========================================
    # 8. DNS PROXY
    # ==========================================

    dns_proxy_host: str = "127.0.0.1"
    dns_proxy_port: int = 53
    dns_blocklist_enabled: bool = True
    dns_safesearch_enabled: bool = True

    # ==========================================
    # 9. SYNC - HEARTBEAT & WEBSOCKET
    # ==========================================

    heartbeat_interval: int = 30
    websocket_enabled: bool = True

    server_url: str = "https://localhost:8000"
    websocket_url: str = "wss://localhost:8000/ws"

    # ==========================================
    # 10. OFFLINE STORAGE
    # ==========================================

    offline_database: str = "data/offline.db"
    offline_queue_enabled: bool = True

    # ==========================================
    # 11. SECURITY - AGENT
    # ==========================================

    hmac_algorithm: str = "SHA256"
    certificate_pinning_enabled: bool = True
    dpapi_enabled: bool = True

    # ==========================================
    # 12. IPC SERVER
    # ==========================================

    ipc_host: str = "127.0.0.1"
    ipc_port: int = 8765
    ipc_token: str = ""

    # ==========================================
    # 13. DASHBOARD
    # ==========================================

    dashboard_enabled: bool = True
    dashboard_title: str = "OpenGuard Kids"

    # ==========================================
    # 14. VALIDATION
    # ==========================================

    model_config = SettingsConfigDict(
        env_file=".env",    
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore"
    )


# Khởi tạo cấu hình dùng chung
settings = Settings()
