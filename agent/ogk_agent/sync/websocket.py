"""Kết nối WebSocket thời gian thực tới `WS /ws/device`.

TODO:
- Kết nối kèm header `Authorization: Bearer <access_token>` (không đưa token lên query string).
- Nhận thông báo tức thì (`command`, `policy_changed`, `revoked`) và gửi phản hồi `ack` / `ping`.
- Tự động kết nối lại theo cơ chế exponential backoff khi mất mạng.
"""
