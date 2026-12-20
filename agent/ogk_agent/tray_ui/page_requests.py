"""Tab 1 — Trang 'Xin thêm giờ / Báo chặn nhầm' và lịch sử phản hồi của Bố/Mẹ."""
from __future__ import annotations

import tkinter as tk
from tkinter import messagebox
from typing import Any, Callable

from ogk_agent.tray_ui.theme import FONT_FAMILY, STATUS_LABELS
from ogk_agent.tray_ui.widgets import PillBadge, PillButton, RoundedCard


def _clear(frame: tk.Frame) -> None:
    for child in frame.winfo_children():
        child.destroy()


class RequestsPage(tk.Frame):
    """Tab 1 — Gửi đề xuất xin thêm giờ / báo chặn nhầm và xem phản hồi của Bố/Mẹ."""

    def __init__(
        self,
        parent: tk.Widget,
        *,
        theme: dict[str, str],
        on_submit: Callable[[dict[str, Any]], None],
    ) -> None:
        super().__init__(parent, bg=theme["bg"])
        self.t = theme
        self._on_submit = on_submit
        self._req_type = "more_time"
        self._min_chip_btns: dict[int, PillButton] = {}
        self._build()

    def _build(self) -> None:
        th = self.t
        hdr = tk.Frame(self, bg=th["bg"])
        hdr.pack(fill=tk.X, pady=(4, 14))
        PillBadge(hdr, text="Tiếng nói của em", bg_outer=th["bg"], bg_fill=th["indigo_bg"], fg=th["indigo_fg"], font=(FONT_FAMILY, 9, "bold"), pad_x=12, height=24).pack(anchor="w")
        tk.Label(hdr, text="Gửi đề xuất tới Bố/Mẹ", font=(FONT_FAMILY, 20, "bold"), fg=th["text"], bg=th["bg"]).pack(anchor="w", pady=(6, 2))
        tk.Label(hdr, text="Em có thể xin thêm thời gian hoàn thành bài tập hoặc báo nếu trang học tập bị chặn nhầm.", font=(FONT_FAMILY, 9), fg=th["text_muted"], bg=th["bg"]).pack(anchor="w")

        grid = tk.Frame(self, bg=th["bg"])
        grid.pack(fill=tk.BOTH, expand=True)
        grid.columnconfigure(0, weight=5, uniform="req")
        grid.columnconfigure(1, weight=7, uniform="req")

        form_card = RoundedCard(grid, bg_outer=th["bg"], bg_inner=th["card_bg"], border_color=th["card_border"], shadow_color=th["card_shadow"], radius=24, pad_x=22, pad_y=20)
        form_card.grid(row=0, column=0, sticky="nsew", padx=(0, 14), pady=(0, 8))
        fb = form_card.body

        tk.Label(fb, text="Em muốn gửi yêu cầu gì?", font=(FONT_FAMILY, 10, "bold"), fg=th["text"], bg=th["card_bg"]).pack(anchor="w", pady=(0, 8))
        type_row = tk.Frame(fb, bg=th["card_bg"])
        type_row.pack(fill=tk.X, pady=(0, 14))
        type_row.columnconfigure(0, weight=1)
        type_row.columnconfigure(1, weight=1)

        self.btn_type_time = PillButton(
            type_row, text="⏰  Xin thêm giờ", command=lambda: self.set_req_type("more_time"),
            bg_outer=th["card_bg"], bg_fill=th["accent"], bg_hover=th["accent_hover"], fg="#ffffff",
            font=(FONT_FAMILY, 9, "bold"), height=38, radius=14, expand_width=True,
        )
        self.btn_type_time.grid(row=0, column=0, sticky="ew", padx=(0, 6))
        self.btn_type_block = PillButton(
            type_row, text="🛡  Báo chặn nhầm", command=lambda: self.set_req_type("false_block"),
            bg_outer=th["card_bg"], bg_fill=th["pill_bg"], bg_hover=th["card_border"], fg=th["text"],
            font=(FONT_FAMILY, 9, "bold"), height=38, radius=14, expand_width=True,
        )
        self.btn_type_block.grid(row=0, column=1, sticky="ew", padx=(6, 0))

        self.mins_section = tk.Frame(fb, bg=th["card_bg"])
        self.mins_section.pack(fill=tk.X, pady=(0, 12))
        tk.Label(self.mins_section, text="Chọn nhanh số phút xin thêm (5–120 phút):", font=(FONT_FAMILY, 9, "bold"), fg=th["text_muted"], bg=th["card_bg"]).pack(anchor="w", pady=(0, 8))
        chips_row = tk.Frame(self.mins_section, bg=th["card_bg"])
        chips_row.pack(fill=tk.X, pady=(0, 8))
        for mins in (10, 15, 30, 45, 60):
            btn = PillButton(
                chips_row, text=f"+{mins}p", command=lambda m=mins: self._pick_minutes(m),
                bg_outer=th["card_bg"], bg_fill=th["indigo_bg"] if mins == 15 else th["soft_item_bg"],
                bg_hover=th["indigo_bg"], fg=th["indigo_fg"] if mins == 15 else th["text"],
                border=th["card_border"], font=(FONT_FAMILY, 9, "bold"), pad_x=11, height=32, radius=12,
            )
            btn.pack(side=tk.LEFT, padx=(0, 6))
            self._min_chip_btns[mins] = btn

        custom_row = tk.Frame(self.mins_section, bg=th["card_bg"])
        custom_row.pack(fill=tk.X)
        tk.Label(custom_row, text="Hoặc nhập số phút:", font=(FONT_FAMILY, 9), fg=th["text_muted"], bg=th["card_bg"]).pack(side=tk.LEFT)
        self.ent_minutes = tk.Entry(
            custom_row, width=8, font=(FONT_FAMILY, 10, "bold"), fg=th["text"], bg=th["soft_item_bg"],
            insertbackground=th["text"], relief="flat", highlightthickness=1, highlightbackground=th["card_border"], highlightcolor=th["accent"],
        )
        self.ent_minutes.insert(0, "15")
        self.ent_minutes.pack(side=tk.LEFT, padx=(8, 0), ipady=4)

        self.domain_section = tk.Frame(fb, bg=th["card_bg"])
        tk.Label(self.domain_section, text="Tên miền trang học tập bị chặn nhầm:", font=(FONT_FAMILY, 9, "bold"), fg=th["text_muted"], bg=th["card_bg"]).pack(anchor="w", pady=(0, 6))
        self.ent_domain = tk.Entry(
            self.domain_section, font=("Consolas", 10), fg=th["text"], bg=th["soft_item_bg"],
            insertbackground=th["text"], relief="flat", highlightthickness=1, highlightbackground=th["card_border"], highlightcolor=th["accent"],
        )
        self.ent_domain.pack(fill=tk.X, ipady=7)
        self.recent_domain_chips = tk.Frame(self.domain_section, bg=th["card_bg"])
        self.recent_domain_chips.pack(fill=tk.X, pady=(6, 0))

        self.lbl_msg_anchor = tk.Label(fb, text="Lời nhắn gửi Bố/Mẹ (VD: Em đang làm bài tập Toán...):", font=(FONT_FAMILY, 9, "bold"), fg=th["text_muted"], bg=th["card_bg"])
        self.lbl_msg_anchor.pack(anchor="w", pady=(4, 6))
        self.txt_msg = tk.Text(
            fb, height=4, font=(FONT_FAMILY, 10), fg=th["text"], bg=th["soft_item_bg"], insertbackground=th["text"],
            relief="flat", wrap=tk.WORD, highlightthickness=1, highlightbackground=th["card_border"], highlightcolor=th["accent"], padx=10, pady=8,
        )
        self.txt_msg.pack(fill=tk.X, pady=(0, 14))
        PillButton(
            fb, text="✉  Gửi đề xuất tới Bố/Mẹ", command=self._handle_submit,
            bg_outer=th["card_bg"], bg_fill=th["accent"], bg_hover=th["accent_hover"], fg="#ffffff",
            font=(FONT_FAMILY, 10, "bold"), height=42, radius=15, expand_width=True,
        ).pack(fill=tk.X)

        hist_card = RoundedCard(grid, bg_outer=th["bg"], bg_inner=th["card_bg"], border_color=th["card_border"], shadow_color=th["card_shadow"], radius=24, pad_x=22, pad_y=20, min_height=390)
        hist_card.grid(row=0, column=1, sticky="nsew", pady=(0, 8))
        tk.Label(hist_card.body, text="Lịch sử phản hồi của Bố/Mẹ", font=(FONT_FAMILY, 12, "bold"), fg=th["text"], bg=th["card_bg"]).pack(anchor="w", pady=(0, 12))
        self.hist_list = tk.Frame(hist_card.body, bg=th["card_bg"])
        self.hist_list.pack(fill=tk.BOTH, expand=True)

    def set_req_type(self, rtype: str, prefill_domain: str = "") -> None:
        th = self.t
        self._req_type = rtype
        if rtype == "more_time":
            self.btn_type_time.set_colors(bg_fill=th["accent"], bg_hover=th["accent_hover"], fg="#ffffff")
            self.btn_type_block.set_colors(bg_fill=th["pill_bg"], bg_hover=th["card_border"], fg=th["text"])
            self.domain_section.pack_forget()
            self.mins_section.pack(fill=tk.X, pady=(0, 12), before=self.lbl_msg_anchor)
        else:
            self.btn_type_block.set_colors(bg_fill=th["accent"], bg_hover=th["accent_hover"], fg="#ffffff")
            self.btn_type_time.set_colors(bg_fill=th["pill_bg"], bg_hover=th["card_border"], fg=th["text"])
            self.mins_section.pack_forget()
            self.domain_section.pack(fill=tk.X, pady=(0, 12), before=self.lbl_msg_anchor)
        if prefill_domain:
            self.ent_domain.delete(0, tk.END)
            self.ent_domain.insert(0, prefill_domain)

    def _pick_minutes(self, mins: int) -> None:
        th = self.t
        self.ent_minutes.delete(0, tk.END)
        self.ent_minutes.insert(0, str(mins))
        for m, btn in self._min_chip_btns.items():
            btn.set_colors(bg_fill=th["indigo_bg"] if m == mins else th["soft_item_bg"], fg=th["indigo_fg"] if m == mins else th["text"])

    def _handle_submit(self) -> None:
        msg = self.txt_msg.get("1.0", tk.END).strip() or None
        payload: dict[str, Any] = {"type": self._req_type, "message": msg}
        if self._req_type == "more_time":
            try:
                mins = int(self.ent_minutes.get().strip())
                if not (5 <= mins <= 120):
                    raise ValueError
            except ValueError:
                messagebox.showerror("OpenPact", "Số phút xin thêm cần nằm trong khoảng 5 đến 120 phút nhé.")
                return
            payload["minutes"] = mins
        else:
            dom = self.ent_domain.get().strip().lower()
            if not dom:
                messagebox.showerror("OpenPact", "Em hãy nhập tên miền bị chặn nhầm (VD: scratch.mit.edu) nhé.")
                return
            payload["subject"] = dom
        self._on_submit(payload)
        self.txt_msg.delete("1.0", tk.END)

    def render(self, requests: list[dict[str, Any]], recent_blocks: list[dict[str, Any]]) -> None:
        th = self.t
        _clear(self.recent_domain_chips)
        seen: list[str] = []
        for blk in recent_blocks:
            if blk.get("kind") == "domain" and blk.get("subject") not in seen:
                seen.append(str(blk["subject"]))
            if len(seen) >= 3:
                break
        if seen:
            tk.Label(self.recent_domain_chips, text="Chọn nhanh:", font=(FONT_FAMILY, 8), fg=th["text_muted"], bg=th["card_bg"]).pack(side=tk.LEFT, padx=(0, 6))
            for dom in seen:
                PillButton(
                    self.recent_domain_chips, text=dom,
                    command=lambda d=dom: (self.ent_domain.delete(0, tk.END), self.ent_domain.insert(0, d)),
                    bg_outer=th["card_bg"], bg_fill=th["soft_item_bg"], bg_hover=th["indigo_bg"], fg=th["text"],
                    border=th["card_border"], font=("Consolas", 8), pad_x=8, height=24, radius=10,
                ).pack(side=tk.LEFT, padx=(0, 4))

        _clear(self.hist_list)
        if not requests:
            tk.Label(self.hist_list, text="Em chưa gửi yêu cầu nào tới Bố/Mẹ.", font=(FONT_FAMILY, 9), fg=th["text_muted"], bg=th["card_bg"], anchor="w").pack(fill=tk.X)
            return
        for req in requests[:8]:
            box = tk.Frame(self.hist_list, bg=th["soft_item_bg"], padx=14, pady=10, highlightthickness=1, highlightbackground=th["card_border"])
            box.pack(fill=tk.X, pady=(0, 8))
            top = tk.Frame(box, bg=th["soft_item_bg"])
            top.pack(fill=tk.X)
            title = f"⏰ Xin thêm {req.get('minutes') or 15} phút" if req.get("type") == "more_time" else f"🛡 Báo chặn nhầm: {req.get('subject') or ''}"
            tk.Label(top, text=title, font=(FONT_FAMILY, 10, "bold"), fg=th["text"], bg=th["soft_item_bg"]).pack(side=tk.LEFT)
            st = str(req.get("status", "pending"))
            s_bg, s_fg = (th["mint_bg"], th["mint_fg"]) if st == "approved" else ((th["rose_bg"], th["rose_fg"]) if st == "denied" else (th["amber_bg"], th["amber_fg"]))
            PillBadge(top, text=STATUS_LABELS.get(st, st), bg_outer=th["soft_item_bg"], bg_fill=s_bg, fg=s_fg, font=(FONT_FAMILY, 8, "bold"), pad_x=9, height=22).pack(side=tk.RIGHT)
            if req.get("message"):
                tk.Label(box, text=f'"{req["message"]}"', font=(FONT_FAMILY, 9), fg=th["text_muted"], bg=th["soft_item_bg"], anchor="w").pack(fill=tk.X, pady=(4, 0))
            if req.get("decision_note"):
                nb = tk.Frame(box, bg=th["indigo_bg"], padx=10, pady=6)
                nb.pack(fill=tk.X, pady=(6, 0))
                tk.Label(nb, text=f"Lời nhắn của Bố/Mẹ: {req['decision_note']}", font=(FONT_FAMILY, 9), fg=th["indigo_fg"], bg=th["indigo_bg"], anchor="w", justify="left", wraplength=420).pack(fill=tk.X)
