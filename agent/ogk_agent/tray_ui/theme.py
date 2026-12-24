"""Hằng số hiển thị, bảng màu Sáng/Tối và tiện ích vẽ hình cho giao diện OpenPact Desktop."""
from __future__ import annotations

import ctypes
import os

from PIL import Image, ImageDraw, ImageTk

FONT_FAMILY = "Segoe UI"

DAY_NAMES = ("Thứ Hai", "Thứ Ba", "Thứ Tư", "Thứ Năm", "Thứ Sáu", "Thứ Bảy", "Chủ Nhật")

AGE_GROUP_LABELS = {
    "6-8": "6 – 8 tuổi",
    "9-11": "9 – 11 tuổi",
    "12-14": "12 – 14 tuổi",
    "15-17": "15 – 17 tuổi",
}

AGE_GROUP_DEFAULTS = {
    "6-8": {"daily_limit_min": 60, "quota_weekday_min": 60, "quota_weekend_min": 120},
    "9-11": {"daily_limit_min": 90, "quota_weekday_min": 90, "quota_weekend_min": 180},
    "12-14": {"daily_limit_min": 120, "quota_weekday_min": 120, "quota_weekend_min": 180},
    "15-17": {"daily_limit_min": 150, "quota_weekday_min": 150, "quota_weekend_min": 240},
}

CATEGORY_LABELS = {
    "education": "Giáo dục & Học tập",
    "entertainment": "Giải trí",
    "social_media": "Mạng xã hội",
    "games": "Trò chơi (Games)",
    "inappropriate": "Nội dung không phù hợp",
    "uncategorized": "Chưa phân loại",
}

LOCK_REASON_LABELS = {
    "": "Đang mở (được phép sử dụng)",
    "parent_lock": "Bố/mẹ đã tạm khóa thiết bị",
    "quota_exceeded": "Đã hết thời gian sử dụng hôm nay",
    "outside_schedule": "Hiện đang ngoài khung giờ được phép",
    "offline_fail_closed": "Mất kết nối máy chủ quá số ngày cho phép",
}

STATUS_LABELS = {
    "pending": "Đang chờ duyệt",
    "approved": "Bố/Mẹ đã duyệt",
    "denied": "Chưa đồng ý",
}

TASK_STATUS_LABELS = {
    "assigned": "Chưa hoàn thành",
    "completed_pending": "Chờ Bố/Mẹ xác nhận",
    "rewarded": "Đã được thưởng giờ!",
    "rejected": "Làm lại nhé",
}

# 2 chế độ màu Sáng / Tối đồng bộ với OpenPact Web
THEMES: list[dict[str, str]] = [
    {
        "id": "light",
        "name": "Sáng",
        "icon": "☀",
        "bg": "#f4f7fc",
        "nav_bg": "#ffffff",
        "card_bg": "#ffffff",
        "card_border": "#e5ebf4",
        "card_shadow": "#e3eaf5",
        "dark_card": "#0f172a",
        "dark_card_2": "#1e293b",
        "dark_btn": "#263147",
        "dark_btn_hover": "#334155",
        "text": "#0f172a",
        "text_muted": "#64748b",
        "text_soft": "#94a3b8",
        "accent": "#2563eb",
        "accent_hover": "#1d4ed8",
        "progress": "#4f46e5",
        "progress_bg": "#e2e8f0",
        "ring_start": "#818cf8",
        "ring_end": "#34d399",
        "pill_bg": "#eef2f7",
        "mint_bg": "#dcfce7",
        "mint_fg": "#047857",
        "mint_soft_bg": "#ecfdf5",
        "mint_soft_fg": "#065f46",
        "indigo_bg": "#e0e7ff",
        "indigo_fg": "#3730a3",
        "amber_bg": "#fef3c7",
        "amber_fg": "#b45309",
        "rose_bg": "#ffe4e6",
        "rose_fg": "#be123c",
        "rose_soft_bg": "#fff1f2",
        "rose_soft_fg": "#9f1239",
        "soft_item_bg": "#f8fafc",
    },
    {
        "id": "dark",
        "name": "Tối",
        "icon": "🌙",
        "bg": "#0b1120",
        "nav_bg": "#111827",
        "card_bg": "#131c31",
        "card_border": "#24324d",
        "card_shadow": "#070b14",
        "dark_card": "#090f1d",
        "dark_card_2": "#1b2640",
        "dark_btn": "#1e2b45",
        "dark_btn_hover": "#2b3b5c",
        "text": "#f8fafc",
        "text_muted": "#94a3b8",
        "text_soft": "#64748b",
        "accent": "#6366f1",
        "accent_hover": "#4f46e5",
        "progress": "#818cf8",
        "progress_bg": "#1e293b",
        "ring_start": "#818cf8",
        "ring_end": "#34d399",
        "pill_bg": "#1e293b",
        "mint_bg": "#064e3b",
        "mint_fg": "#6ee7b7",
        "mint_soft_bg": "#0a2e26",
        "mint_soft_fg": "#a7f3d0",
        "indigo_bg": "#312e81",
        "indigo_fg": "#c7d2fe",
        "amber_bg": "#451a03",
        "amber_fg": "#fcd34d",
        "rose_bg": "#4c0519",
        "rose_fg": "#fda4af",
        "rose_soft_bg": "#360c1a",
        "rose_soft_fg": "#fecdd3",
        "soft_item_bg": "#1a253d",
    },
]


def enable_windows_dpi_awareness() -> None:
    """Bật chế độ High-DPI trên Windows để chữ và hình bo góc sắc nét."""
    if os.name != "nt":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def format_duration(seconds: int) -> str:
    sec = max(0, int(seconds))
    mins = sec // 60
    h, m = divmod(mins, 60)
    return f"{h}g {m:02d}p" if h > 0 else f"{m}p"


def format_schedule_row(row: str) -> str:
    """Chuyển chuỗi 48 ô `'0'/'1'` thành các khung giờ dễ hiểu (VD: `07:00–21:00`)."""
    if len(row) != 48:
        return "Không xác định"
    ranges: list[str] = []
    start: int | None = None
    for i, ch in enumerate(row):
        if ch == "1" and start is None:
            start = i
        elif ch != "1" and start is not None:
            ranges.append(f"{start // 2:02d}:{(start % 2) * 30:02d}–{i // 2:02d}:{(i % 2) * 30:02d}")
            start = None
    if start is not None:
        ranges.append(f"{start // 2:02d}:{(start % 2) * 30:02d}–24:00")
    return ", ".join(ranges) if ranges else "Không có khung giờ mở"


def _hex_to_rgb(color: str) -> tuple[int, int, int]:
    c = color.lstrip("#")
    return (int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16))


def _blend_color(c1: str, c2: str, t: float) -> str:
    r1, g1, b1 = _hex_to_rgb(c1)
    r2, g2, b2 = _hex_to_rgb(c2)
    return f"#{int(r1 + (r2 - r1) * t):02x}{int(g1 + (g2 - g1) * t):02x}{int(b1 + (b2 - b1) * t):02x}"


def make_openpact_logo_photo(size: int = 38) -> ImageTk.PhotoImage:
    """Vẽ biểu tượng OpenPact (nền xanh đậm bo góc + 2 vòng tròn đan xen) sắc nét 4x."""
    scale = 4
    s = size * scale
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle((0, 0, s - 1, s - 1), radius=int(s * 0.28), fill="#0f172a")

    stroke = max(4, int(s * 0.085))
    r = int(s * 0.19)
    cy = s // 2
    draw.ellipse((int(s * 0.41) - r, cy - r, int(s * 0.41) + r, cy + r), outline="#38bdf8", width=stroke)
    draw.ellipse((int(s * 0.59) - r, cy - r, int(s * 0.59) + r, cy + r), outline="#818cf8", width=stroke)
    ir = max(3, int(s * 0.06))
    draw.ellipse((s // 2 - ir, cy - ir, s // 2 + ir, cy + ir), fill="#34d399")
    return ImageTk.PhotoImage(img.resize((size, size), Image.Resampling.LANCZOS))


def make_eye_ring_photo(
    size: int,
    fraction: float,
    bg_hex: str,
    track_hex: str,
    start_hex: str,
    end_hex: str,
) -> ImageTk.PhotoImage:
    """Vẽ vòng tròn tiến trình nghỉ mắt 20-20-20 khử răng cưa 3x bằng Pillow."""
    scale = 3
    s = size * scale
    pad = int(14 * scale)
    stroke = int(10 * scale)
    img = Image.new("RGBA", (s, s), _hex_to_rgb(bg_hex) + (255,))
    draw = ImageDraw.Draw(img)
    bbox = (pad, pad, s - pad, s - pad)

    draw.arc(bbox, start=0, end=360, fill=track_hex, width=stroke)

    frac = max(0.0, min(1.0, fraction))
    if frac > 0.002:
        total_deg = 360.0 * frac
        steps = max(12, int(total_deg / 4))
        for i in range(steps):
            a0 = -90.0 + (total_deg * i / steps)
            a1 = -90.0 + (total_deg * (i + 1) / steps) + 1.2
            col = _blend_color(start_hex, end_hex, i / max(1, steps - 1))
            draw.arc(bbox, start=a0, end=a1, fill=col, width=stroke)

    return ImageTk.PhotoImage(img.resize((size, size), Image.Resampling.LANCZOS))
