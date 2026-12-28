"""Tab 0 — Trang 'Hôm nay em đã dùng gì?' (Nghỉ mắt 20-20-20 + thời lượng + ứng dụng/web)."""
from __future__ import annotations

import tkinter as tk
from tkinter import messagebox
from typing import Any, Callable

from PIL import ImageTk

from ogk_agent.tray_ui.theme import (
    AGE_GROUP_LABELS,
    CATEGORY_LABELS,
    FONT_FAMILY,
    LOCK_REASON_LABELS,
    format_duration,
    make_eye_ring_photo,
)
from ogk_agent.tray_ui.widgets import PillBadge, PillButton, RoundedCard, RoundedProgressBar


def _clear(frame: tk.Frame) -> None:
    for child in frame.winfo_children():
        child.destroy()


class TodayPage(tk.Frame):
    """Tab 0 — Hôm nay em đã dùng gì? (Thẻ nghỉ mắt 20-20-20 + thời lượng + ứng dụng/web)."""

    def __init__(
        self,
        parent: tk.Widget,
        *,
        theme: dict[str, str],
        on_open_request: Callable[[str, str], None],
    ) -> None:
        super().__init__(parent, bg=theme["bg"])
        self.t = theme
        self._on_open_request = on_open_request

        self._preset_min = 20
        self._total_sec = 20 * 60
        self._left_sec = 20 * 60
        self._running = False
        self._break_mode = False
        self._after_id: str | None = None
        self._ring_photo: ImageTk.PhotoImage | None = None
        self._latest_block_key: str = ""
        self._dismissed_block_key: str = ""

        self._build()

    def _build(self) -> None:
        th = self.t

        self.lock_banner = RoundedCard(self, bg_outer=th["bg"], bg_inner="#e11d48", radius=18, pad_x=18, pad_y=12)
        lr = self.lock_banner.body
        lock_left = tk.Frame(lr, bg="#e11d48")
        lock_left.pack(side=tk.LEFT, fill=tk.X, expand=True)
        tk.Label(lock_left, text="TRẠNG THÁI MÁY TÍNH", font=(FONT_FAMILY, 8, "bold"), fg="#ffe4e6", bg="#e11d48").pack(anchor="w")
        self.lbl_lock_banner = tk.Label(lock_left, text="", font=(FONT_FAMILY, 10, "bold"), fg="#ffffff", bg="#e11d48", anchor="w")
        self.lbl_lock_banner.pack(anchor="w")
        PillButton(
            lr, text="Xin thêm giờ", command=lambda: self._on_open_request("more_time", ""),
            bg_outer="#e11d48", bg_fill="#ffffff", bg_hover="#ffe4e6", fg="#be123c",
            font=(FONT_FAMILY, 9, "bold"), pad_x=14, height=34,
        ).pack(side=tk.RIGHT, padx=(10, 0))

        self.grace_banner = RoundedCard(self, bg_outer=th["bg"], bg_inner="#d97706", radius=18, pad_x=18, pad_y=12)
        gr = self.grace_banner.body
        grace_left = tk.Frame(gr, bg="#d97706")
        grace_left.pack(side=tk.LEFT, fill=tk.X, expand=True)
        tk.Label(grace_left, text="⏳  KHOẢNG ÂN HẠN LƯU BÀI (60 GIÂY)", font=(FONT_FAMILY, 8, "bold"), fg="#fef3c7", bg="#d97706").pack(anchor="w")
        self.lbl_grace_banner = tk.Label(grace_left, text="", font=(FONT_FAMILY, 10, "bold"), fg="#ffffff", bg="#d97706", anchor="w")
        self.lbl_grace_banner.pack(anchor="w")
        PillButton(
            gr, text="Xin thêm giờ", command=lambda: self._on_open_request("more_time", ""),
            bg_outer="#d97706", bg_fill="#ffffff", bg_hover="#fef3c7", fg="#b45309",
            font=(FONT_FAMILY, 9, "bold"), pad_x=14, height=34,
        ).pack(side=tk.RIGHT, padx=(10, 0))

        self.task_banner = RoundedCard(self, bg_outer=th["bg"], bg_inner=th["accent"], radius=18, pad_x=18, pad_y=12)
        tr = self.task_banner.body
        task_left = tk.Frame(tr, bg=th["accent"])
        task_left.pack(side=tk.LEFT, fill=tk.X, expand=True)
        tk.Label(task_left, text="📬  HỘP THƯ CÓ THÔNG BÁO MỚI", font=(FONT_FAMILY, 8, "bold"), fg="#e0e7ff", bg=th["accent"]).pack(anchor="w")
        self.lbl_task_banner = tk.Label(task_left, text="", font=(FONT_FAMILY, 10, "bold"), fg="#ffffff", bg=th["accent"], anchor="w")
        self.lbl_task_banner.pack(anchor="w")
        PillButton(
            tr, text="Mở hộp thư", command=lambda: self._on_open_request("inbox", ""),
            bg_outer=th["accent"], bg_fill="#ffffff", bg_hover="#eef2ff", fg=th["accent"],
            font=(FONT_FAMILY, 9, "bold"), pad_x=14, height=34,
        ).pack(side=tk.RIGHT, padx=(10, 0))

        self.tray_banner = RoundedCard(self, bg_outer=th["bg"], bg_inner="#be123c", radius=18, pad_x=18, pad_y=12)
        tyr = self.tray_banner.body
        tray_left = tk.Frame(tyr, bg="#be123c")
        tray_left.pack(side=tk.LEFT, fill=tk.X, expand=True)
        tk.Label(
            tray_left,
            text="⚠  MẤT TÍN HIỆU BIỂU TƯỢNG · TẠM DỪNG GIÁM SÁT",
            font=(FONT_FAMILY, 8, "bold"),
            fg="#ffe4e6",
            bg="#be123c",
        ).pack(anchor="w")
        self.lbl_tray_banner = tk.Label(
            tray_left,
            text="",
            font=(FONT_FAMILY, 10, "bold"),
            fg="#ffffff",
            bg="#be123c",
            anchor="w",
            wraplength=660,
            justify="left",
        )
        self.lbl_tray_banner.pack(anchor="w")

        self.pause_banner = RoundedCard(self, bg_outer=th["bg"], bg_inner="#0f766e", radius=18, pad_x=18, pad_y=12)
        pr = self.pause_banner.body
        pause_left = tk.Frame(pr, bg="#0f766e")
        pause_left.pack(side=tk.LEFT, fill=tk.X, expand=True)
        tk.Label(pause_left, text="⏸  ĐANG TẠM NGHỈ BẢO VỆ (2H)", font=(FONT_FAMILY, 8, "bold"), fg="#ccfbf1", bg="#0f766e").pack(anchor="w")
        self.lbl_pause_banner = tk.Label(pause_left, text="", font=(FONT_FAMILY, 10, "bold"), fg="#ffffff", bg="#0f766e", anchor="w", wraplength=660, justify="left")
        self.lbl_pause_banner.pack(anchor="w")

        self.block_banner = RoundedCard(self, bg_outer=th["bg"], bg_inner="#b45309", radius=18, pad_x=18, pad_y=12)
        br = self.block_banner.body
        block_left = tk.Frame(br, bg="#b45309")
        block_left.pack(side=tk.LEFT, fill=tk.X, expand=True)
        tk.Label(block_left, text="🛡️  THÔNG BÁO CHẶN & QUY TẮC ÁP DỤNG", font=(FONT_FAMILY, 8, "bold"), fg="#fef3c7", bg="#b45309").pack(anchor="w")
        self.lbl_block_banner = tk.Label(block_left, text="", font=(FONT_FAMILY, 9, "bold"), fg="#ffffff", bg="#b45309", anchor="w", wraplength=620, justify="left")
        self.lbl_block_banner.pack(anchor="w")
        PillButton(
            br, text="Đã hiểu", command=self._dismiss_block_banner,
            bg_outer="#b45309", bg_fill="#ffffff", bg_hover="#fef3c7", fg="#92400e",
            font=(FONT_FAMILY, 9, "bold"), pad_x=12, height=32,
        ).pack(side=tk.RIGHT, padx=(10, 0))

        self.hdr = tk.Frame(self, bg=th["bg"])
        self.hdr.pack(fill=tk.X, pady=(4, 14))
        hdr_left = tk.Frame(self.hdr, bg=th["bg"])
        hdr_left.pack(side=tk.LEFT, fill=tk.X, expand=True)

        self.badge_top = PillBadge(
            hdr_left, text="Góc nhìn minh bạch của bé ngoan", bg_outer=th["bg"],
            bg_fill=th["mint_bg"], fg=th["mint_fg"], font=(FONT_FAMILY, 9, "bold"), pad_x=12, height=24,
        )
        self.badge_top.pack(anchor="w")
        tk.Label(hdr_left, text="Hôm nay em đã dùng gì?", font=(FONT_FAMILY, 21, "bold"), fg=th["text"], bg=th["bg"]).pack(anchor="w", pady=(6, 2))
        tk.Label(
            hdr_left,
            text="Số liệu này giống hệt những gì Bố/Mẹ nhìn thấy — không có gì bị giấu hay theo dõi lén.",
            font=(FONT_FAMILY, 9), fg=th["text_muted"], bg=th["bg"],
        ).pack(anchor="w")

        self.btn_open_inbox = PillButton(
            self.hdr, text="📬  Hộp thư & Xin thêm giờ", command=lambda: self._on_open_request("more_time", ""),
            bg_outer=th["bg"], bg_fill=th["accent"], bg_hover=th["accent_hover"], fg="#ffffff",
            font=(FONT_FAMILY, 10, "bold"), pad_x=18, height=42,
        )
        self.btn_open_inbox.pack(side=tk.RIGHT, anchor="s", pady=(0, 4))

        grid = tk.Frame(self, bg=th["bg"])
        grid.pack(fill=tk.BOTH, expand=True)
        grid.columnconfigure(0, weight=5, uniform="bento")
        grid.columnconfigure(1, weight=7, uniform="bento")

        self._build_eye_card(grid)
        self._build_right_cards(grid)

    def _build_eye_card(self, grid: tk.Frame) -> None:
        th = self.t
        eye_card = RoundedCard(
            grid, bg_outer=th["bg"], bg_inner=th["dark_card"],
            border_color=th["card_border"] if th["id"] == "dark" else "",
            shadow_color=th["card_shadow"], radius=26, pad_x=22, pad_y=20, min_height=420,
        )
        eye_card.grid(row=0, column=0, sticky="nsew", padx=(0, 14), pady=(0, 8))
        eb = eye_card.body

        eb_top = tk.Frame(eb, bg=th["dark_card"])
        eb_top.pack(fill=tk.X)
        tk.Label(eb_top, text="👁  Nghỉ mắt 20–20–20", font=(FONT_FAMILY, 10, "bold"), fg="#a5b4fc", bg=th["dark_card"]).pack(side=tk.LEFT)

        eb_presets = tk.Frame(eb_top, bg=th["dark_card"])
        eb_presets.pack(side=tk.RIGHT)
        self.btn_pomo_20 = PillButton(
            eb_presets, text="20p", command=lambda: self._set_preset(20),
            bg_outer=th["dark_card"], bg_fill="#334155", bg_hover="#475569", fg="#ffffff",
            font=(FONT_FAMILY, 9, "bold"), pad_x=11, height=28, radius=10,
        )
        self.btn_pomo_20.pack(side=tk.LEFT, padx=(0, 6))
        self.btn_pomo_30 = PillButton(
            eb_presets, text="30p", command=lambda: self._set_preset(30),
            bg_outer=th["dark_card"], bg_fill=th["dark_card_2"], bg_hover="#334155", fg="#94a3b8",
            font=(FONT_FAMILY, 9, "bold"), pad_x=11, height=28, radius=10,
        )
        self.btn_pomo_30.pack(side=tk.LEFT)

        self.eye_canvas = tk.Canvas(eb, width=224, height=224, bg=th["dark_card"], highlightthickness=0, bd=0)
        self.eye_canvas.pack(pady=24)
        self._redraw_ring()

        eb_btns = tk.Frame(eb, bg=th["dark_card"])
        eb_btns.pack(fill=tk.X, pady=(6, 0))
        eb_btns.columnconfigure(0, weight=1)
        self.btn_toggle = PillButton(
            eb_btns, text="Bắt đầu đếm nghỉ mắt", command=self._toggle_pomo,
            bg_outer=th["dark_card"], bg_fill="#ffffff", bg_hover="#f1f5f9", fg="#0f172a",
            font=(FONT_FAMILY, 10, "bold"), pad_x=16, height=42, radius=14, expand_width=True,
        )
        self.btn_toggle.grid(row=0, column=0, sticky="ew", padx=(0, 8))
        PillButton(
            eb_btns, text="Đặt lại", command=lambda: self._set_preset(self._preset_min),
            bg_outer=th["dark_card"], bg_fill=th["dark_btn"], bg_hover=th["dark_btn_hover"], fg="#ffffff",
            font=(FONT_FAMILY, 10, "bold"), pad_x=16, height=42, radius=14,
        ).grid(row=0, column=1)

    def _build_right_cards(self, grid: tk.Frame) -> None:
        th = self.t
        right = tk.Frame(grid, bg=th["bg"])
        right.grid(row=0, column=1, sticky="nsew", pady=(0, 8))

        quota_card = RoundedCard(
            right, bg_outer=th["bg"], bg_inner=th["card_bg"],
            border_color=th["card_border"], shadow_color=th["card_shadow"], radius=24, pad_x=24, pad_y=20,
        )
        quota_card.pack(fill=tk.X, pady=(0, 14))
        qb = quota_card.body

        q_top = tk.Frame(qb, bg=th["card_bg"])
        q_top.pack(fill=tk.X)
        tk.Label(q_top, text="Thời gian dùng máy tính hôm nay của em", font=(FONT_FAMILY, 10, "bold"), fg=th["text_muted"], bg=th["card_bg"]).pack(side=tk.LEFT)
        self.badge_remaining = PillBadge(
            q_top, text="Còn 0p", bg_outer=th["card_bg"], bg_fill=th["mint_bg"], fg=th["mint_fg"],
            font=(FONT_FAMILY, 9, "bold"), pad_x=10, height=24,
        )
        self.badge_remaining.pack(side=tk.RIGHT)

        q_mid = tk.Frame(qb, bg=th["card_bg"])
        q_mid.pack(fill=tk.X, pady=(10, 12))
        self.lbl_used_big = tk.Label(q_mid, text="0p", font=(FONT_FAMILY, 28, "bold"), fg=th["text"], bg=th["card_bg"])
        self.lbl_used_big.pack(side=tk.LEFT)
        self.lbl_limit_right = tk.Label(q_mid, text="Hạn mức 1g 30p", font=(FONT_FAMILY, 10, "bold"), fg=th["text_soft"], bg=th["card_bg"])
        self.lbl_limit_right.pack(side=tk.RIGHT, anchor="s", pady=(0, 6))

        self.quota_bar = RoundedProgressBar(qb, bg_outer=th["card_bg"], track_color=th["progress_bg"], fill_color=th["progress"], height=11)
        self.quota_bar.pack(fill=tk.X, pady=(0, 12))
        tk.Label(
            qb,
            text="Trước khi hết giờ 10, 5 và 1 phút, máy sẽ nhắc trước và có 60 giây ân hạn để em lưu bài đang làm.",
            font=(FONT_FAMILY, 9), fg=th["text_muted"], bg=th["card_bg"], anchor="w", justify="left", wraplength=500,
        ).pack(fill=tk.X)

        sub_grid = tk.Frame(right, bg=th["bg"])
        sub_grid.pack(fill=tk.BOTH, expand=True)
        sub_grid.columnconfigure(0, weight=1, uniform="mini")
        sub_grid.columnconfigure(1, weight=1, uniform="mini")

        apps_card = RoundedCard(
            sub_grid, bg_outer=th["bg"], bg_inner=th["card_bg"],
            border_color=th["card_border"], shadow_color=th["card_shadow"], radius=22, pad_x=20, pad_y=18, min_height=196,
        )
        apps_card.grid(row=0, column=0, sticky="nsew", padx=(0, 7))
        tk.Label(apps_card.body, text="Ứng dụng & Ngân sách", font=(FONT_FAMILY, 11, "bold"), fg=th["text"], bg=th["card_bg"], anchor="w").pack(fill=tk.X, pady=(0, 10))
        self.apps_list_box = tk.Frame(apps_card.body, bg=th["card_bg"])
        self.apps_list_box.pack(fill=tk.BOTH, expand=True)

        web_card = RoundedCard(
            sub_grid, bg_outer=th["bg"], bg_inner=th["card_bg"],
            border_color=th["card_border"], shadow_color=th["card_shadow"], radius=22, pad_x=20, pad_y=18, min_height=196,
        )
        web_card.grid(row=0, column=1, sticky="nsew", padx=(7, 0))
        tk.Label(web_card.body, text="Trang web gần đây / Đã chặn", font=(FONT_FAMILY, 11, "bold"), fg=th["text"], bg=th["card_bg"], anchor="w").pack(fill=tk.X, pady=(0, 10))
        self.web_list_box = tk.Frame(web_card.body, bg=th["card_bg"])
        self.web_list_box.pack(fill=tk.BOTH, expand=True)

    # ---------- Điều khiển bộ đếm nghỉ mắt ----------

    def _set_preset(self, mins: int) -> None:
        self._preset_min = mins
        self._break_mode = False
        self._running = False
        if self._after_id:
            self.after_cancel(self._after_id)
            self._after_id = None
        self._total_sec = mins * 60
        self._left_sec = mins * 60
        self._sync_pomo_buttons()
        self._redraw_ring()

    def _sync_pomo_buttons(self) -> None:
        th = self.t
        if self._preset_min == 20:
            self.btn_pomo_20.set_colors(bg_fill="#334155", fg="#ffffff")
            self.btn_pomo_30.set_colors(bg_fill=th["dark_card_2"], fg="#94a3b8")
        else:
            self.btn_pomo_20.set_colors(bg_fill=th["dark_card_2"], fg="#94a3b8")
            self.btn_pomo_30.set_colors(bg_fill="#334155", fg="#ffffff")
        if self._running:
            self.btn_toggle.set_text("Tạm dừng nghỉ mắt")
        elif self._break_mode:
            self.btn_toggle.set_text("Tiếp tục nghỉ mắt 20 giây")
        else:
            self.btn_toggle.set_text("Bắt đầu đếm nghỉ mắt")

    def _toggle_pomo(self) -> None:
        self._running = not self._running
        self._sync_pomo_buttons()
        if self._running:
            self._tick_pomo()
        elif self._after_id:
            self.after_cancel(self._after_id)
            self._after_id = None

    def _tick_pomo(self) -> None:
        if not self._running:
            return
        if self._left_sec > 0:
            self._left_sec -= 1
            self._redraw_ring()
            self._after_id = self.after(1000, self._tick_pomo)
            return
        if not self._break_mode:
            self._break_mode = True
            self._total_sec = 20
            self._left_sec = 20
            self._redraw_ring()
            self._after_id = self.after(1000, self._tick_pomo)
        else:
            self._set_preset(self._preset_min)
            messagebox.showinfo("OpenPact — Nghỉ mắt xong rồi!", "Giỏi lắm! Đôi mắt của em đã được thư giãn 20 giây.")

    def _redraw_ring(self) -> None:
        th = self.t
        c = self.eye_canvas
        c.delete("all")
        total = max(1, self._total_sec)
        frac = 0.0 if (not self._running and self._left_sec == self._total_sec) else (total - self._left_sec) / total
        self._ring_photo = make_eye_ring_photo(
            224, frac, bg_hex=th["dark_card"], track_hex=th["dark_card_2"],
            start_hex="#34d399" if self._break_mode else th["ring_start"],
            end_hex="#10b981" if self._break_mode else th["ring_end"],
        )
        c.create_image(112, 112, image=self._ring_photo)
        mm, ss = divmod(self._left_sec, 60)
        c.create_text(112, 102, text=f"{mm:02d}:{ss:02d}", fill="#34d399" if self._break_mode else "#ffffff", font=(FONT_FAMILY, 28, "bold"))
        sub = "Nhìn ra xa 6m trong 20 giây!" if self._break_mode else f"Cứ {self._preset_min}p nhìn xa 20 giây"
        c.create_text(112, 136, text=sub, fill="#a7f3d0" if self._break_mode else "#94a3b8", font=(FONT_FAMILY, 9))

    def render(
        self,
        status: dict[str, Any],
        policy: dict[str, Any],
        tasks: list[dict[str, Any]] | None = None,
    ) -> None:
        th = self.t
        q = status.get("quota") or {}
        dev_name = status.get("device_name") or "bé ngoan"
        age_group = status.get("age_group") or policy.get("age_group") or "9-11"
        age_label = status.get("age_label") or policy.get("age_label") or AGE_GROUP_LABELS.get(age_group, "")
        age_txt = f" · {age_label}" if age_label else ""
        self.badge_top.set_text_and_colors(f"Góc nhìn minh bạch của {dev_name}{age_txt}", bg_outer=th["bg"], bg_fill=th["mint_bg"], fg=th["mint_fg"])

        tray_suspended = bool(
            status.get("monitoring_suspended") or policy.get("monitoring_suspended") or q.get("tray_suspended")
        )
        raw_parent_paused = (
            status.get("parent_paused")
            if "parent_paused" in status
            else (
                policy.get("parent_paused")
                if "parent_paused" in policy
                else (status.get("paused") or policy.get("paused") or q.get("paused"))
            )
        )
        parent_paused = bool((not tray_suspended) and raw_parent_paused)
        paused_until = str(status.get("paused_until") or policy.get("paused_until") or q.get("paused_until") or "")
        if tray_suspended:
            self.pause_banner.pack_forget()
            self.lbl_tray_banner.configure(
                text="Mất biểu tượng hoặc tín hiệu OpenPact — Agent tự tạm dừng giám sát và chỉ chạy lại khi icon hiển thị trở lại."
            )
            self.tray_banner.pack(fill=tk.X, pady=(0, 12), before=self.hdr)
        elif parent_paused:
            self.tray_banner.pack_forget()
            until_txt = f" đến {paused_until[:16].replace('T', ' ')} UTC" if paused_until else ""
            self.lbl_pause_banner.configure(
                text=f"Bố/Mẹ đang tạm tắt giới hạn & bộ lọc{until_txt}. Không trừ giờ sử dụng trong lúc tạm nghỉ."
            )
            self.pause_banner.pack(fill=tk.X, pady=(0, 12), before=self.hdr)
        else:
            self.tray_banner.pack_forget()
            self.pause_banner.pack_forget()

        recent_blocks_top = policy.get("recent_blocks") or []
        if recent_blocks_top:
            latest = recent_blocks_top[0]
            bkey = f"{latest.get('ts', '')}|{latest.get('kind', '')}|{latest.get('subject', '')}|{latest.get('reason', '')}"
            self._latest_block_key = bkey
            if bkey != self._dismissed_block_key:
                kind_lbl = "Trang web" if latest.get("kind") == "domain" else "Ứng dụng"
                subj_txt = str(latest.get("subject", ""))
                reason_txt = str(latest.get("reason", "")) or "Theo quy tắc bảo vệ hiện hành"
                self.lbl_block_banner.configure(text=f"{kind_lbl} {subj_txt} đã bị chặn — {reason_txt}.")
                self.block_banner.pack(fill=tk.X, pady=(0, 12), before=self.hdr)
            else:
                self.block_banner.pack_forget()
        else:
            self._latest_block_key = ""
            self.block_banner.pack_forget()

        if q.get("locked"):
            reason = q.get("lock_reason", "")
            r_text = LOCK_REASON_LABELS.get(reason, f"Đang tạm khóa ({reason})")
            self.lbl_lock_banner.configure(text=f"{r_text}. Em có thể gửi lời xin thêm giờ nếu cần làm bài tập nhé!")
            self.lock_banner.pack(fill=tk.X, pady=(0, 12), before=self.hdr)
            self.grace_banner.pack_forget()
        elif q.get("in_grace_period"):
            g_rem = int(q.get("grace_remaining_sec", 0))
            self.lbl_grace_banner.configure(text=f"Đã hết thời gian hôm nay — còn {g_rem} giây để em lưu bài trước khi máy tự khóa!")
            self.grace_banner.pack(fill=tk.X, pady=(0, 12), before=self.hdr)
            self.lock_banner.pack_forget()
        else:
            self.lock_banner.pack_forget()
            self.grace_banner.pack_forget()

        unread_tasks = sum(1 for t in (tasks or []) if t.get("status") in ("assigned", "rejected"))
        if unread_tasks > 0:
            self.lbl_task_banner.configure(
                text=f"Bố/Mẹ vừa gửi {unread_tasks} nhiệm vụ thưởng giờ cho em — mở hộp thư để xem và phản hồi nhé!"
            )
            self.task_banner.pack(fill=tk.X, pady=(0, 12), before=self.hdr)
            self.btn_open_inbox.set_text(f"📬  Hộp thư & Xin thêm giờ ({unread_tasks})")
        else:
            self.task_banner.pack_forget()
            self.btn_open_inbox.set_text("📬  Hộp thư & Xin thêm giờ")

        used = int(q.get("used_today_sec", 0))
        limit = int(q.get("limit_sec", 0))
        rem = int(q.get("remaining_sec", 0))
        frac = (used / limit) if limit > 0 else 0.0

        self.lbl_used_big.configure(text=format_duration(used))
        self.lbl_limit_right.configure(text=f"Hạn mức {format_duration(limit)}" if limit > 0 else "Chưa đặt hạn mức")
        if tray_suspended:
            bar_color = "#e11d48"
            self.badge_remaining.set_text_and_colors("Tạm dừng", bg_outer=th["card_bg"], bg_fill=th["rose_bg"], fg=th["rose_fg"])
        elif parent_paused:
            bar_color = th["mint_fg"]
            self.badge_remaining.set_text_and_colors("Tạm nghỉ 2h", bg_outer=th["card_bg"], bg_fill=th["mint_bg"], fg=th["mint_fg"])
        elif q.get("locked"):
            bar_color = "#e11d48"
            self.badge_remaining.set_text_and_colors("Đã hết giờ", bg_outer=th["card_bg"], bg_fill=th["rose_bg"], fg=th["rose_fg"])
        elif q.get("grace_active") or q.get("in_grace_period"):
            g_rem = max(0, int(q.get("grace_remaining_sec", 0)))
            bar_color = "#d97706"
            self.badge_remaining.set_text_and_colors(f"Ân hạn {g_rem}s", bg_outer=th["card_bg"], bg_fill=th["amber_bg"], fg=th["amber_fg"])
        elif limit > 0 and rem <= 0:
            bar_color = "#e11d48"
            self.badge_remaining.set_text_and_colors("Đã hết giờ", bg_outer=th["card_bg"], bg_fill=th["rose_bg"], fg=th["rose_fg"])
        elif limit > 0 and rem <= 10 * 60:
            bar_color = "#f59e0b"
            self.badge_remaining.set_text_and_colors(f"Còn {format_duration(rem)}", bg_outer=th["card_bg"], bg_fill=th["amber_bg"], fg=th["amber_fg"])
        else:
            bar_color = th["progress"]
            self.badge_remaining.set_text_and_colors(f"Còn {format_duration(rem)}" if limit > 0 else "Đang mở", bg_outer=th["card_bg"], bg_fill=th["mint_bg"], fg=th["mint_fg"])
        self.quota_bar.set_value(frac, fill_color=bar_color, track_color=th["progress_bg"], bg_outer=th["card_bg"])

        _clear(self.apps_list_box)
        cat_budgets = q.get("category_budgets") or {}
        top_apps = status.get("top_apps") or []
        if top_apps:
            for item in top_apps[:4]:
                row = tk.Frame(self.apps_list_box, bg=th["soft_item_bg"], padx=10, pady=7)
                row.pack(fill=tk.X, pady=(0, 6))
                tk.Label(row, text=str(item.get("name", "")), font=(FONT_FAMILY, 9, "bold"), fg=th["text"], bg=th["soft_item_bg"]).pack(side=tk.LEFT)
                tk.Label(row, text=format_duration(int(item.get("duration_sec", 0))), font=(FONT_FAMILY, 9, "bold"), fg=th["progress"], bg=th["soft_item_bg"]).pack(side=tk.RIGHT)
        elif cat_budgets:
            for cat, info in list(cat_budgets.items())[:4]:
                row = tk.Frame(self.apps_list_box, bg=th["soft_item_bg"], padx=10, pady=7)
                row.pack(fill=tk.X, pady=(0, 6))
                tk.Label(row, text=CATEGORY_LABELS.get(cat, cat), font=(FONT_FAMILY, 9, "bold"), fg=th["text"], bg=th["soft_item_bg"]).pack(side=tk.LEFT)
                lim_val = info.get("limit_sec")
                val_txt = (
                    f"{format_duration(info['used_sec'])} / Không giới hạn"
                    if lim_val is None or info.get("unlimited")
                    else f"{format_duration(info['used_sec'])} / {format_duration(lim_val)}"
                )
                tk.Label(row, text=val_txt, font=(FONT_FAMILY, 9, "bold"), fg=th["progress"], bg=th["soft_item_bg"]).pack(side=tk.RIGHT)
        else:
            tk.Label(self.apps_list_box, text="Chưa có dữ liệu.", font=(FONT_FAMILY, 9), fg=th["text_muted"], bg=th["card_bg"], anchor="w").pack(fill=tk.X)

        _clear(self.web_list_box)
        recent_blocks = policy.get("recent_blocks") or []
        top_domains = status.get("top_domains") or []
        if top_domains:
            for item in top_domains[:4]:
                row = tk.Frame(self.web_list_box, bg=th["soft_item_bg"], padx=10, pady=7)
                row.pack(fill=tk.X, pady=(0, 6))
                tk.Label(row, text=str(item.get("domain", "")), font=("Consolas", 9, "bold"), fg=th["text"], bg=th["soft_item_bg"]).pack(side=tk.LEFT)
                tk.Label(row, text=str(item.get("count", "")), font=(FONT_FAMILY, 9, "bold"), fg=th["mint_fg"], bg=th["soft_item_bg"]).pack(side=tk.RIGHT)
        elif recent_blocks:
            for blk in recent_blocks[:4]:
                row = tk.Frame(self.web_list_box, bg=th["soft_item_bg"], padx=10, pady=6)
                row.pack(fill=tk.X, pady=(0, 6))
                subj = str(blk.get("subject", ""))
                tk.Label(row, text=subj, font=("Consolas", 9, "bold"), fg=th["text"], bg=th["soft_item_bg"]).pack(side=tk.LEFT)
                if blk.get("kind") == "domain":
                    lbl = tk.Label(row, text="Báo nhầm", font=(FONT_FAMILY, 8, "bold"), fg=th["accent"], bg=th["soft_item_bg"], cursor="hand2")
                    lbl.pack(side=tk.RIGHT)
                    lbl.bind("<Button-1>", lambda _e, d=subj: self._on_open_request("false_block", d))
                else:
                    tk.Label(row, text="Đã chặn", font=(FONT_FAMILY, 8, "bold"), fg=th["rose_fg"], bg=th["soft_item_bg"]).pack(side=tk.RIGHT)
        else:
            tk.Label(self.web_list_box, text="Chưa có dữ liệu.", font=(FONT_FAMILY, 9), fg=th["text_muted"], bg=th["card_bg"], anchor="w").pack(fill=tk.X)

    def _dismiss_block_banner(self) -> None:
        self._dismissed_block_key = self._latest_block_key
        self.block_banner.pack_forget()
