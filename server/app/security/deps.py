"""Dependency dùng chung cho mọi router: lấy phiên, người dùng, kiểm vai trò và CSRF."""
import hashlib
import secrets

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.db import get_db, utcnow
from app.models.user import AuthSession, User

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def client_ip(request: Request) -> str:
    # Nếu đặt sau reverse proxy, cần cấu hình proxy headers của Uvicorn thay vì tin X-Forwarded-For thô.
    return request.client.host if request.client else "unknown"


def _unauthorized() -> HTTPException:
    return HTTPException(status.HTTP_401_UNAUTHORIZED, "Chưa đăng nhập hoặc phiên đã hết hạn.")


def get_current_session(request: Request, db: Session = Depends(get_db)) -> AuthSession:
    token = request.cookies.get(settings.session_cookie_name)
    if not token:
        raise _unauthorized()
    sess = db.scalar(select(AuthSession).where(AuthSession.token_hash == hash_token(token)))
    if sess is None:
        raise _unauthorized()
    if sess.expires_at <= utcnow():
        db.delete(sess)
        db.commit()
        raise _unauthorized()
    return sess


def get_current_user(sess: AuthSession = Depends(get_current_session)) -> User:
    return sess.user


def require_role(*roles: str):
    def dep(user: User = Depends(get_current_user)) -> User:
        if user.role not in roles:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Không đủ quyền thực hiện thao tác này.")
        return user

    return dep


def require_csrf(request: Request, sess: AuthSession = Depends(get_current_session)) -> AuthSession:
    """Mọi thao tác ghi phải gửi header X-CSRF-Token khớp với token gắn trong phiên."""
    if request.method not in SAFE_METHODS:
        sent = request.headers.get("X-CSRF-Token", "")
        if not secrets.compare_digest(sent, sess.csrf_token):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "CSRF token không hợp lệ.")
    return sess
