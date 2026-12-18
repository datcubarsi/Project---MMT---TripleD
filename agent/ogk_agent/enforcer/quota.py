"""Theo dõi thời lượng sử dụng trong ngày và thực thi hạn mức (quota).

TODO:
- Đếm thời gian hoạt động thực tế (`used_today_sec`) theo ngày thường (`quota_weekday_min`) và cuối tuần (`quota_weekend_min`).
- Áp dụng ngân sách theo danh mục (`category_budgets_min`) và cộng thêm giờ khi nhận lệnh `add_time`.
- Phát cảnh báo (`quota_warning`) trước khi hết giờ và kích hoạt khóa máy (`locked`) khi vượt hạn mức hoặc nhận lệnh `lock`.
"""
