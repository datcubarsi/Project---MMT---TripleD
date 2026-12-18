"""Bảng màu, lời giải thích và hình linh vật dùng cho cửa sổ của trẻ."""
from __future__ import annotations

import sys
from pathlib import Path

# Giúp chạy thẳng file này mà không bị lỗi thiếu đường dẫn
_AGENT_ROOT = str(Path(__file__).resolve().parents[2])
if _AGENT_ROOT not in sys.path:
    sys.path.insert(0, _AGENT_ROOT)

# Bộ màu sắc tươi sáng, dịu mắt cho giao diện của trẻ
_KID_THEME = {
    "bg_main": "#FFFBF2",
    "bg_tab2": "#FFF5FA",
    "bg_tab3": "#FEFCE8",
    "banner_left": "#4F46E5",
    "banner_right": "#0EA5E9",
    "sky_bg": "#E0F2FE",
    "sky_border": "#38BDF8",
    "sky_title": "#0369A1",
    "mint_bg": "#ECFDF5",
    "mint_border": "#10B981",
    "mint_title": "#047857",
    "pink_bg": "#FCE7F3",
    "pink_border": "#F472B6",
    "pink_title": "#BE185D",
    "lavender_bg": "#EDE9FE",
    "lavender_border": "#A78BFA",
    "lavender_title": "#6D28D9",
    "sun_bg": "#FEF3C7",
    "sun_border": "#FBBF24",
    "sun_title": "#B45309",
    "coral_bg": "#FFF1F2",
    "coral_border": "#FB7185",
    "coral_title": "#BE123C",
    "blue_bg": "#EFF6FF",
    "blue_border": "#60A5FA",
    "blue_title": "#1D4ED8",
}


def build_transparency_text() -> str:
    """Tạo đoạn giải thích dễ hiểu cho trẻ biết phần mềm ghi nhận và không ghi nhận gì."""
    return (
        "Chào em! OpenGuard Kids là người bạn đồng hành cùng em và Bố/Mẹ.\n\n"
        "1. Những gì bạn nhỏ OpenGuard GHI NHẬN:\n"
        "• Tên ứng dụng em mở và số phút dùng máy để nhắc em nghỉ mắt (quy tắc 20-20-20).\n"
        "• Chỉ tên trang web (ví dụ wikipedia.org) để bảo vệ em khỏi trang xấu.\n\n"
        "2. Những gì phần mềm KHÔNG BAO GIỜ LÀM:\n"
        "• Không chụp ảnh màn hình, không bật camera hay micro.\n"
        "• Không đọc bàn phím, tin nhắn hay email của em.\n"
        "• Không lưu đường dẫn chi tiết em đang xem và tự xóa dữ liệu sau 90 ngày.\n\n"
        "3. Quyền của em:\n"
        "• Em luôn thấy biểu tượng rực rỡ này khi phần mềm chạy.\n"
        "• Em xem được cùng bộ báo cáo & nhật ký thay đổi luật giống Bố/Mẹ (NT5).\n"
        "• Em có thể bấm 'Xin thêm giờ' hoặc 'Em nghĩ trang này bị chặn nhầm' bất cứ lúc nào."
    )


def format_block_explanation(subject: str, reason: str, rule_owner: str = "Phụ huynh") -> dict[str, str]:
    """Tạo câu giải thích lý do khi một ứng dụng hoặc trang web bị tạm khóa."""
    return {
        "title": f"'{subject}' đang tạm khóa theo thỏa ước gia đình",
        "reason": reason,
        "set_by": f"Người đặt luật: {rule_owner}",
        "hint": "Nếu em cần trang/ứng dụng này cho việc học, hãy bấm 'Em nghĩ trang này bị chặn nhầm'.",
    }


def format_duration_vi(seconds: int | None) -> str:
    """Đổi số giây thành chữ tiếng Việt dễ đọc (giờ, phút, giây)."""
    if seconds is None:
        return "Không giới hạn (Đang tạm nghỉ)"
    mins = max(0, int(seconds) // 60)
    secs = max(0, int(seconds) % 60)
    h, m = divmod(mins, 60)
    if h > 0:
        return f"{h} giờ {m:02d} phút"
    if mins > 0:
        return f"{mins} phút {secs:02d} giây"
    return f"{secs} giây"


def make_mascot_image(size: int = 58, mood: str = "happy"):
    """Vẽ hình mặt bạn đồng hành theo tâm trạng (vui, nhắc nhở hoặc đang khóa)."""
    from PIL import Image, ImageDraw

    hi = size * 2
    img = Image.new("RGBA", (hi, hi), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    palettes = {
        "happy": ((254, 240, 138, 255), (16, 185, 129, 255), (244, 114, 182, 210)),
        "warning": ((254, 243, 199, 255), (245, 158, 11, 255), (251, 146, 60, 210)),
        "locked": ((243, 232, 255, 255), (139, 92, 246, 255), (192, 132, 252, 210)),
    }
    fill_c, rim_c, cheek_c = palettes.get(mood, palettes["happy"])

    # Vẽ khuôn mặt tròn theo tâm trạng
    pad = int(hi * 0.08)
    draw.ellipse((pad, pad, hi - pad, hi - pad), fill=fill_c, outline=rim_c, width=max(4, hi // 16))
    # Ngôi sao nhỏ trên đỉnh đầu
    cx = hi // 2
    draw.polygon([(cx, 2), (cx + hi // 12, pad + 6), (cx - hi // 12, pad + 6)], fill=(250, 204, 21, 255))

    # Mắt và má hồng
    eye_y = int(hi * 0.40)
    eye_r = max(3, hi // 15)
    draw.ellipse((int(hi * 0.32) - eye_r, eye_y - eye_r, int(hi * 0.32) + eye_r, eye_y + eye_r), fill=(30, 41, 59, 255))
    draw.ellipse((int(hi * 0.68) - eye_r, eye_y - eye_r, int(hi * 0.68) + eye_r, eye_y + eye_r), fill=(30, 41, 59, 255))
    # Đốm sáng trong mắt
    spark = max(2, eye_r // 2)
    draw.ellipse((int(hi * 0.31) - spark, eye_y - spark, int(hi * 0.31), eye_y), fill=(255, 255, 255, 255))
    draw.ellipse((int(hi * 0.67) - spark, eye_y - spark, int(hi * 0.67), eye_y), fill=(255, 255, 255, 255))

    ck_w = hi // 10
    ck_y = int(hi * 0.56)
    draw.ellipse((int(hi * 0.22), ck_y, int(hi * 0.22) + ck_w, ck_y + ck_w // 2), fill=cheek_c)
    draw.ellipse((int(hi * 0.78) - ck_w, ck_y, int(hi * 0.78), ck_y + ck_w // 2), fill=cheek_c)

    # Vẽ miệng: bị khóa thì mím thẳng, bình thường thì cười
    if mood == "locked":
        draw.line([(int(hi * 0.40), int(hi * 0.67)), (int(hi * 0.60), int(hi * 0.67))], fill=(109, 40, 217, 255), width=max(3, hi // 20))
    else:
        draw.arc((int(hi * 0.35), int(hi * 0.50), int(hi * 0.65), int(hi * 0.75)), start=15, end=165, fill=(225, 29, 72, 255), width=max(3, hi // 18))

    return img.resize((size, size), Image.Resampling.LANCZOS)
