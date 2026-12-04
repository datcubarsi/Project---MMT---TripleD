import time
from collections import defaultdict, deque
from threading import Lock

from fastapi import HTTPException, Request, status

_hits: dict[str, deque] = defaultdict(deque)
_lock = Lock()


def reset() -> None:
    """Dùng trong test."""
    with _lock:
        _hits.clear()


def rate_limit(name: str, rate: tuple[int, int]):
    """Giới hạn theo IP, cửa sổ trượt. Lưu trong RAM nên chỉ đúng với 1 worker;
    nếu chạy nhiều worker cần chuyển sang Redis (nêu rõ giới hạn này trong báo cáo)."""
    max_calls, window = rate

    def dep(request: Request) -> None:
        ip = request.client.host if request.client else "unknown"
        key = f"{name}:{ip}"
        now = time.monotonic()
        with _lock:
            q = _hits[key]
            while q and now - q[0] > window:
                q.popleft()
            if len(q) >= max_calls:
                retry = int(window - (now - q[0])) + 1
                raise HTTPException(
                    status.HTTP_429_TOO_MANY_REQUESTS,
                    "Quá nhiều yêu cầu, vui lòng thử lại sau.",
                    headers={"Retry-After": str(retry)},
                )
            q.append(now)

    return dep
