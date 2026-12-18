"""Hàng đợi sự kiện ngoại tuyến và đồng bộ theo lô lên `POST /events/batch`.

TODO:
- Lưu tạm sự kiện vào `storage.sqlite_cache` kèm `event_id` duy nhất (chống trùng phía server) khi mất kết nối.
- Đẩy dữ liệu theo lô (tối đa theo giới hạn batch của server) khi có mạng trở lại và xóa khỏi hàng đợi sau khi server xác nhận.
"""
