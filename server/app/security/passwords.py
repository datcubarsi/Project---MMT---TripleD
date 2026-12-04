from passlib.context import CryptContext

_ctx = CryptContext(schemes=["argon2"], deprecated="auto")
# Băm giả để mất thời gian tương đương khi email không tồn tại (chống dò email qua thời gian phản hồi)
_DUMMY_HASH = _ctx.hash("ogk-dummy-password-for-timing")


def hash_password(password: str) -> str:
    return _ctx.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return _ctx.verify(password, password_hash)
    except Exception:
        return False


def needs_rehash(password_hash: str) -> bool:
    return _ctx.needs_update(password_hash)


def burn_time(password: str) -> None:
    _ctx.verify(password, _DUMMY_HASH)
