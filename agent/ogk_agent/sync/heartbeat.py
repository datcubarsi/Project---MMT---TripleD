"""Gửi nhịp tim định kỳ (mỗi 60 giây) lên endpoint `POST /heartbeat`.

TODO:
- Gửi `policy_version`, `used_today_sec`, `locked`, `agent_version`, `agent_time`.
- Nhận `server_time`, `clock_skew_sec`, `policy_version`, và danh sách `commands` đang chờ.
- Tự động gọi `GET /policy/device?version=...` nếu phát hiện lệch phiên bản policy; xử lý làm mới token qua `POST /enroll/refresh` khi hết hạn.
"""
