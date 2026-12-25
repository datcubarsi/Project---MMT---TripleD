"""Tab 2 — Trang 'Minh bạch & Nhật ký luật' (Cam kết, lịch 7 ngày, quy tắc web/app và nhật ký chặn)."""
from __future__ import annotations

import tkinter as tk
from typing import Any, Callable

from ogk_agent.tray_ui.theme import (
    AGE_GROUP_DEFAULTS,
    AGE_GROUP_LABELS,
    CATEGORY_LABELS,
    DAY_NAMES,
    FONT_FAMILY,
    format_duration,
    format_schedule_row,
)
from ogk_agent.tray_ui.widgets import PillBadge, PillButton, RoundedCard


def _clear(frame: tk.Frame) -> None:
    for child in frame.winfo_children():
        child.destroy()


class TransparencyRulesPage(tk.Frame):
    """Tab 2 — Minh bạch hai chiều, lịch 7 ngày, quy tắc lọc Web/App và nhật ký chặn."""

    def __init__(
        self,
        parent: tk.Widget,
        *,
        theme: dict[str, str],
        on_report_false_block: Callable[[str], None],
    ) -> None:
        super().__init__(parent, bg=theme["bg"])
        self.t = theme
        self._on_report = on_report_false_block
        self._build()

    def _build(self) -> None:
        th = self.t
        self.tamper_banner = RoundedCard(self, bg_outer=th["bg"], bg_inner="#be123c", radius=18, pad_x=18, pad_y=12)
        tb = self.tamper_banner.body
        tk.Label(tb, text="⚠  CẢNH BÁO BẢO MẬT · CHỮ KÝ POLICY KHÔNG HỢP LỆ", font=(FONT_FAMILY, 8, "bold"), fg="#ffe4e6", bg="#be123c").pack(anchor="w")
        self.lbl_tamper_banner = tk.Label(tb, text="", font=(FONT_FAMILY, 9, "bold"), fg="#ffffff", bg="#be123c", anchor="w", justify="left", wraplength=900)
        self.lbl_tamper_banner.pack(anchor="w", pady=(2, 0))

        self.hdr = tk.Frame(self, bg=th["bg"])
        self.hdr.pack(fill=tk.X, pady=(4, 14))
        hdr = self.hdr
        PillBadge(hdr, text="Minh bạch hai chiều", bg_outer=th["bg"], bg_fill=th["indigo_bg"], fg=th["indigo_fg"], font=(FONT_FAMILY, 9, "bold"), pad_x=12, height=24).pack(anchor="w")
        tk.Label(hdr, text="Ứng dụng này ghi nhận gì & Quy tắc hiện tại", font=(FONT_FAMILY, 20, "bold"), fg=th["text"], bg=th["bg"]).pack(anchor="w", pady=(6, 2))
        tk.Label(hdr, text="Mọi quy tắc và điều OpenPact làm đều công khai rõ ràng để em và Bố/Mẹ cùng đồng thuận.", font=(FONT_FAMILY, 9), fg=th["text_muted"], bg=th["bg"]).pack(anchor="w")

        row1 = tk.Frame(self, bg=th["bg"])
        row1.pack(fill=tk.X, pady=(0, 14))
        row1.columnconfigure(0, weight=1, uniform="p1")
        row1.columnconfigure(1, weight=1, uniform="p1")

        self._build_promise_card(
            row1, 0, "✅  Những gì OpenPact ghi nhận", th["mint_fg"], th["mint_soft_bg"], th["mint_soft_fg"],
            (
                ("Thời lượng dùng máy:", "Chỉ đếm số phút sử dụng để nhắc em nghỉ mắt và nghỉ đúng giờ."),
                ("Chỉ tên trang web:", "Chỉ ghi tên miền (VD: wikipedia.org), không lưu chi tiết trang em đọc."),
                ("Luôn mở học tập & Tổng đài 111:", "Các trang giáo dục & tongdai111.vn không bao giờ bị chặn."),
            ),
            pad=(0, 7),
        )
        self._build_promise_card(
            row1, 1, "🛡  Những gì OpenPact KHÔNG BAO GIỜ làm", th["rose_fg"], th["rose_soft_bg"], th["rose_soft_fg"],
            (
                ("Không chụp màn hình, không bật camera/micro:", "Không bao giờ quay lén hay chụp ảnh màn hình của em."),
                ("Không đọc phím gõ, tin nhắn, email:", "Không biết em gõ gì hay trò chuyện gì với bạn bè."),
                ("Không chạy ẩn lén lút:", "Biểu tượng OpenPact luôn hiện rõ ở góc màn hình để em nhìn thấy."),
            ),
            pad=(7, 0),
        )

        row2 = tk.Frame(self, bg=th["bg"])
        row2.pack(fill=tk.X, pady=(0, 14))
        row2.columnconfigure(0, weight=1, uniform="p2")
        row2.columnconfigure(1, weight=1, uniform="p2")

        c_sched = RoundedCard(row2, bg_outer=th["bg"], bg_inner=th["card_bg"], border_color=th["card_border"], shadow_color=th["card_shadow"], radius=22, pad_x=20, pad_y=18)
        c_sched.grid(row=0, column=0, sticky="nsew", padx=(0, 7))
        tk.Label(c_sched.body, text="📅  Hạn mức & Khung giờ trong tuần", font=(FONT_FAMILY, 11, "bold"), fg=th["text"], bg=th["card_bg"]).pack(anchor="w", pady=(0, 8))
        self.sched_box = tk.Frame(c_sched.body, bg=th["card_bg"])
        self.sched_box.pack(fill=tk.BOTH, expand=True)

        c_rules = RoundedCard(row2, bg_outer=th["bg"], bg_inner=th["card_bg"], border_color=th["card_border"], shadow_color=th["card_shadow"], radius=22, pad_x=20, pad_y=18)
        c_rules.grid(row=0, column=1, sticky="nsew", padx=(7, 0))
        tk.Label(c_rules.body, text="🌐  Quy tắc lọc Web & Ứng dụng", font=(FONT_FAMILY, 11, "bold"), fg=th["text"], bg=th["card_bg"]).pack(anchor="w", pady=(0, 8))
        self.rules_box = tk.Frame(c_rules.body, bg=th["card_bg"])
        self.rules_box.pack(fill=tk.BOTH, expand=True)

        c_blocks = RoundedCard(self, bg_outer=th["bg"], bg_inner=th["card_bg"], border_color=th["card_border"], shadow_color=th["card_shadow"], radius=22, pad_x=20, pad_y=18)
        c_blocks.pack(fill=tk.X, pady=(0, 12))
        tk.Label(c_blocks.body, text="📋  Nhật ký trang web / ứng dụng bị chặn gần đây", font=(FONT_FAMILY, 11, "bold"), fg=th["text"], bg=th["card_bg"]).pack(anchor="w", pady=(0, 8))
        self.blocks_box = tk.Frame(c_blocks.body, bg=th["card_bg"])
        self.blocks_box.pack(fill=tk.X)

    def _build_promise_card(
        self,
        parent: tk.Frame,
        col: int,
        heading: str,
        head_fg: str,
        item_bg: str,
        item_fg: str,
        items: tuple[tuple[str, str], ...],
        pad: tuple[int, int],
    ) -> None:
        th = self.t
        card = RoundedCard(parent, bg_outer=th["bg"], bg_inner=th["card_bg"], border_color=th["card_border"], shadow_color=th["card_shadow"], radius=22, pad_x=20, pad_y=18)
        card.grid(row=0, column=col, sticky="nsew", padx=pad)
        tk.Label(card.body, text=heading, font=(FONT_FAMILY, 11, "bold"), fg=head_fg, bg=th["card_bg"]).pack(anchor="w", pady=(0, 10))
        for title, desc in items:
            box = tk.Frame(card.body, bg=item_bg, padx=12, pady=8)
            box.pack(fill=tk.X, pady=(0, 7))
            tk.Label(box, text=f"{title} {desc}", font=(FONT_FAMILY, 9), fg=item_fg, bg=item_bg, justify="left", anchor="w", wraplength=410).pack(fill=tk.X)

    def render(self, policy: dict[str, Any]) -> None:
        th = self.t
        if policy.get("policy_tampered"):
            alert = policy.get("tamper_alert") if isinstance(policy.get("tamper_alert"), dict) else {}
            msg = str(
                alert.get("message")
                or "Phát hiện có người đã chỉnh sửa policy không hợp lệ (chữ ký HMAC không khớp)!"
            )
            self.lbl_tamper_banner.configure(
                text=f"{msg} Đang hiển thị chính sách hợp lệ gần nhất (v{policy.get('version', 0)})."
            )
            self.tamper_banner.pack(fill=tk.X, pady=(0, 12), before=self.hdr)
        else:
            self.tamper_banner.pack_forget()

        pdata = policy.get("data") or {}
        age_group = policy.get("age_group") or "9-11"
        age_label = policy.get("age_label") or AGE_GROUP_LABELS.get(age_group, "9 – 11 tuổi")
        daily_min = policy.get("daily_limit_min") or AGE_GROUP_DEFAULTS.get(age_group, {}).get("daily_limit_min", 90)
        _clear(self.sched_box)
        badges = tk.Frame(self.sched_box, bg=th["card_bg"])
        badges.pack(fill=tk.X, pady=(0, 8))
        PillBadge(badges, text=f"{age_label} ({daily_min}p/ngày)", bg_outer=th["card_bg"], bg_fill=th["amber_bg"], fg=th["amber_fg"], font=(FONT_FAMILY, 8, "bold"), pad_x=10, height=24).pack(side=tk.LEFT, padx=(0, 6))
        PillBadge(badges, text=f"Ngày thường: {format_duration(int(pdata.get('quota_weekday_min', 90)) * 60)}", bg_outer=th["card_bg"], bg_fill=th["indigo_bg"], fg=th["indigo_fg"], font=(FONT_FAMILY, 8, "bold"), pad_x=10, height=24).pack(side=tk.LEFT, padx=(0, 6))
        PillBadge(badges, text=f"Cuối tuần: {format_duration(int(pdata.get('quota_weekend_min', 180)) * 60)}", bg_outer=th["card_bg"], bg_fill=th["mint_bg"], fg=th["mint_fg"], font=(FONT_FAMILY, 8, "bold"), pad_x=10, height=24).pack(side=tk.LEFT)

        sched = pdata.get("schedule") or []
        for idx, day in enumerate(DAY_NAMES):
            row = tk.Frame(self.sched_box, bg=th["soft_item_bg"], padx=10, pady=4)
            row.pack(fill=tk.X, pady=(0, 4))
            tk.Label(row, text=day, font=(FONT_FAMILY, 9, "bold"), fg=th["text"], bg=th["soft_item_bg"]).pack(side=tk.LEFT)
            tk.Label(row, text=format_schedule_row(sched[idx]) if idx < len(sched) else "07:00–21:00", font=("Consolas", 9), fg=th["text_muted"], bg=th["soft_item_bg"]).pack(side=tk.RIGHT)

        _clear(self.rules_box)
        blocked_cats = [CATEGORY_LABELS.get(c, c) for c in (pdata.get("blocked_categories") or [])]
        apps_names = [a.get("name", "") for a in (pdata.get("apps") or []) if a.get("name")]
        offline = pdata.get("offline") or {}
        for label, value, bg_c, fg_c in (
            ("Nhóm web đang chặn", ", ".join(blocked_cats) or "Không có", th["rose_bg"], th["rose_fg"]),
            ("Tên miền chặn đích danh", ", ".join(pdata.get("blocked_domains") or []) or "Không có", th["amber_bg"], th["amber_fg"]),
            ("Luôn cho phép (gồm NT6)", ", ".join(pdata.get("allowed_domains") or []) or "tongdai111.vn, moet.gov.vn...", th["mint_bg"], th["mint_fg"]),
            (f"Ứng dụng ({pdata.get('app_mode', 'blocklist')})", ", ".join(apps_names) or "Không có quy tắc riêng", th["indigo_bg"], th["indigo_fg"]),
            ("Khi mất mạng", f"{offline.get('mode', 'fail_closed')} (tối đa {offline.get('max_days', 3)} ngày)", th["pill_bg"], th["text"]),
        ):
            r = tk.Frame(self.rules_box, bg=th["soft_item_bg"], padx=10, pady=7)
            r.pack(fill=tk.X, pady=(0, 6))
            tk.Label(r, text=label, font=(FONT_FAMILY, 8, "bold"), fg=fg_c, bg=bg_c, padx=6, pady=2).pack(anchor="w")
            tk.Label(r, text=value, font=(FONT_FAMILY, 9), fg=th["text"], bg=th["soft_item_bg"], anchor="w", justify="left", wraplength=390).pack(fill=tk.X, pady=(4, 0))

        _clear(self.blocks_box)
        recent_blocks = policy.get("recent_blocks") or []
        if not recent_blocks:
            tk.Label(self.blocks_box, text="Chưa có trang web hay ứng dụng nào bị chặn gần đây.", font=(FONT_FAMILY, 9), fg=th["text_muted"], bg=th["card_bg"], anchor="w").pack(fill=tk.X)
            return
        for blk in recent_blocks[:10]:
            row = tk.Frame(self.blocks_box, bg=th["soft_item_bg"], padx=12, pady=7)
            row.pack(fill=tk.X, pady=(0, 6))
            ts = str(blk.get("ts", ""))[:19].replace("T", " ")
            kind = "Web" if blk.get("kind") == "domain" else "App"
            subj = str(blk.get("subject", ""))
            tk.Label(row, text=f"[{kind}] {subj}", font=("Consolas", 9, "bold"), fg=th["text"], bg=th["soft_item_bg"]).pack(side=tk.LEFT)
            tk.Label(row, text=f" · {blk.get('reason', '')} ({ts})", font=(FONT_FAMILY, 8), fg=th["text_muted"], bg=th["soft_item_bg"]).pack(side=tk.LEFT)
            if blk.get("kind") == "domain":
                PillButton(
                    row, text="Báo chặn nhầm", command=lambda d=subj: self._on_report(d),
                    bg_outer=th["soft_item_bg"], bg_fill=th["indigo_bg"], bg_hover=th["accent"], fg=th["indigo_fg"],
                    font=(FONT_FAMILY, 8, "bold"), pad_x=10, height=24, radius=10,
                ).pack(side=tk.RIGHT)
