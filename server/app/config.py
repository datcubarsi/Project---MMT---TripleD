import os
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

_DEV_KEY = "ludat-hoangduong-trinhdanh-tripleD-chuoi-nay-sinh-ngau-nhien-cho-crypto"

class Settings(BaseSettings):

    # ==========================================
    # 1. APPLICATION
    # ==========================================

    app_name: str = "OpenPact"
    app_env: str = "development"
    debug: bool = True

    # ==========================================
    # 2. DATABASE
    # ==========================================

    database_url: str = os.getenv("OGK_DATABASE_URL", "sqlite:///./openpact.db") #Đặt tên sau

    # ==========================================
    # 3. AUTHENTICATION - PASSWORD
    # ==========================================

    min_password_length: int = 10
    max_password_length: int = 128

    max_failed_logins: int = 5
    lockout_minutes: int = 15

    # ==========================================
    # 4. AUTHENTICATION - SESSION
    # ==========================================

    session_ttl_hours: int = 12
    session_cookie_name: str = "ogk_session"
    cookie_secure: bool = os.getenv("OGK_COOKIE_SECURE", "true").lower() != "false"


    # ==========================================
    # 5. RATE LIMITING - ENROLL - TOKEN
    # ==========================================

    login_rate: tuple[int, int] = (10, 60)
    register_rate: tuple[int, int] = (5, 3600)
    enroll_claim_rate: tuple[int, int] = (10, 600)
    refresh_rate: tuple[int, int] = (30, 600)

    enroll_code_length: int = 8
    enroll_code_ttl_min: int = 10
    access_token_ttl_min: int = 15        
    refresh_token_ttl_days: int = 30
    
    # ==========================================
    # 6. SECURITY - PASSWORD & POLICY
    # ==========================================

    policy_signing_secret: str = ""
    master_key: str = os.getenv("OGK_MASTER_KEY", _DEV_KEY)

    # ==========================================
    # 7. EVENTS - COMMANDS
    # ==========================================

    events_max_batch: int = 500
    events_max_future_min: int = 10          # từ chối sự kiện có ts ở tương lai quá 10 phút
    command_ttl_min: int = 60                # lệnh chờ quá 60 phút thì bỏ
    max_pending_requests_per_device: int = 5

    # ==========================================
    retention_days: int = int(os.getenv("OGK_RETENTION_DAYS", "90"))
    retention_interval_hours: int = 24
    extra_always_allowed_domains: str = os.getenv("OGK_ALWAYS_ALLOWED", "") #Thêm vào sau

    cors_origins: str ="http://localhost:3000, http://127.0.0.1:5173, http://localhost:5500"

settings = Settings()
