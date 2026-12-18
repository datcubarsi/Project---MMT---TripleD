"""Xác thực chữ ký HMAC-SHA256 cho policy nhận từ server (`GET /policy/device`).

TODO:
- Chuẩn hóa JSON `{"child_id": ..., "version": ..., "data": ...}` với `sort_keys=True`, `separators=(",", ":")`, `ensure_ascii=False`, `allow_nan=False`.
- Tính HMAC-SHA256 bằng `device_key` lưu an toàn và đối chiếu bằng `hmac.compare_digest`.
- Từ chối áp dụng policy nếu chữ ký không khớp hoặc có dấu hiệu bị giả mạo.
"""
