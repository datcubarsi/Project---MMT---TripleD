"""Giám sát và chặn/mở ứng dụng theo danh sách quy tắc (`app_mode`: blocklist / allowlist).

TODO:
- Quét tiến trình đang chạy trên Windows và đối chiếu tên ứng dụng + mã băm SHA-256 tệp thực thi (`apps`).
- Chặn tiến trình vi phạm và ghi nhận sự kiện `app_start`, `app_stop`, `blocked_app`.
"""
