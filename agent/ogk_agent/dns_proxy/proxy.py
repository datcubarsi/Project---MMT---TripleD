"""Máy chủ DNS Proxy cục bộ lắng nghe tại `127.0.0.1:53` (UDP/TCP).

TODO:
- Tiếp nhận truy vấn DNS từ hệ thống Windows và chuyển tiếp các truy vấn hợp lệ lên upstream DNS.
- Ghi nhận sự kiện `domain_query` / `blocked_domain` (chỉ lưu tên miền, không thu thập URL đầy đủ).
- Cấu hình / khôi phục DNS adapter của Windows khi service bật hoặc dừng an toàn.
"""
