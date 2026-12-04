#=================LƯU Ý==============#
# 1. Cấu trúc quan hệ User – Device – Event. giả định data có format  User-Device-Event
# nếu format khác sẽ fix lại sau

from datetime import datetime
from collections import Counter
from collections.abc import Mapping
from typing import Any


def generate_usage_report(
    events: list[Mapping[str, Any]],
    start_date: datetime,
    end_date: datetime,
) -> dict[str, Any]:
    """
    Tổng hợp dữ liệu sử dụng ứng dụng trong một khoảng thời gian.
    """

    if start_date > end_date:
        raise ValueError("start_date không được lớn hơn end_date.")

    total_duration = 0
    total_events = 0
    app_usage = Counter()

    for event in events:
        event_time = event.get("created_at")

        if not isinstance(event_time, datetime):
            continue

        if not start_date <= event_time <= end_date:
            continue

        duration = event.get("duration", 0)
        app_name = event.get("app_name", "Unknown")

        if isinstance(duration, bool) or not isinstance(duration, (int, float)):
            continue

        if duration < 0:
            continue

        if not isinstance(app_name, str):
            app_name = "Unknown"

        total_duration += duration
        app_usage[app_name] += duration
        total_events += 1

    return {
        "start_date": start_date.isoformat(),
        "end_date": end_date.isoformat(),
        "total_duration": total_duration,
        "total_events": total_events,
        "app_usage": dict(app_usage),
    }

# lấy data từ hàm 1 để lọc theo deviced Id 
def generate_device_report(
    device_id: str,
    events: list[Mapping[str, Any]],
    start_date: datetime,
    end_date: datetime,
) -> dict[str, Any]:
    """
    Tạo báo cáo hoạt động theo thiết bị.
    """

    device_events = [
        event for event in events
        if event.get("device_id") == device_id
    ]

    usage_report = generate_usage_report(
        events=device_events,
        start_date=start_date,
        end_date=end_date,
    )

    return {
        "device_id": device_id,
        "report": usage_report,
    }

# lấy data hàm 1 để lọc theo user Id
def generate_user_report(
    user_id: str,
    events: list[Mapping[str, Any]],
    start_date: datetime,
    end_date: datetime,
) -> dict[str, Any]:
    """
    Tạo báo cáo hoạt động theo người dùng.
    """

    user_events = [
        event for event in events
        if event.get("user_id") == user_id
    ]

    usage_report = generate_usage_report(
        events=user_events,
        start_date=start_date,
        end_date=end_date,
    )

    return {
        "user_id": user_id,
        "report": usage_report,
    }
