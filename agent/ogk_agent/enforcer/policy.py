"""Nạp, xác thực và áp dụng bản chính sách (policy) mới nhất.

TODO:
- Đọc policy đã cache từ `storage.sqlite_cache` khi khởi động / ngoại tuyến.
- Kiểm tra thời gian hợp lệ theo ma trận khung giờ 7x48 (`schedule`) và quy tắc `offline` (`fail_closed` / `fail_open`).
- Phân phối cấu hình chặn/cho phép xuống `dns_proxy`, `quota`, và `app_control`.
"""
