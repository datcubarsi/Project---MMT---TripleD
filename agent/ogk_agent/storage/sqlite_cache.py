"""Lớp truy cập SQLite cache cục bộ cho OGK Agent.

TODO:
- Tạo schema và quản lý kết nối SQLite an toàn giữa các luồng (WAL mode).
- Lưu cache policy đã xác thực chữ ký, trạng thái `used_today_sec`, danh sách `command_id` đã xử lý (chống chạy trùng), và bảng hàng đợi sự kiện ngoại tuyến.
"""
