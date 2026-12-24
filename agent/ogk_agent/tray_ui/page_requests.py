"""Tab 1 — Hộp thư hai chiều (Bố/Mẹ ↔ Em) có thông báo và gửi đề xuất xin thêm giờ / báo chặn nhầm."""
from __future__ import annotations

import json
import tkinter as tk
from datetime import datetime
from tkinter import messagebox
from typing import Any, Callable

from ogk_agent.tray_ui.theme import FONT_FAMILY, STATUS_LABELS, TASK_STATUS_LABELS
from ogk_agent.tray_ui.widgets import PillBadge, PillButton, RoundedCard


def _clear(frame: tk.Frame) -> None:
    for child in frame.winfo_children():
        child.destroy()


def _fmt_iso_short(value: str | None) -> str:
    if not value:
        return ""
    raw = str(value).strip()
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return dt.strftime("%d/%m %H:%M")
    except ValueError:
        return raw[:16]


class RequestsPage(tk.Frame):
    """Tab 1 — Form gửi đề xuất tới Bố/Mẹ + Hộp thư 2 chiều (Nhiệm vụ Bố/Mẹ giao, phản hồi của em & lịch sử đề xuất)."""

    def __init__(
        self,
        parent: tk.Widget,
        *,
        theme: dict[str, str],
        on_submit: Callable[[dict[str, Any]], None],
        on_complete_task: Callable[[str, str | None], None] | None = None,
    ) -> None:
        super().__init__(parent, bg=theme["bg"])
        self.t = theme
        self._on_submit = on_submit
        self._on_complete_task = on_complete_task
        self._req_type = "more_time"
        self._inbox_filter = "all"  # all | parent_task | child_request
        self._min_chip_btns: dict[int, PillButton] = {}
        self._filter_btns: dict[str, PillButton] = {}
        self._draft_notes: dict[str, str] = {}
        self._note_entries: dict[str, tk.Entry] = {}
        self._last_requests: list[dict[str, Any]] = []
        self._last_tasks: list[dict[str, Any]] = []
        self._last_inbox_sig: str = ""
        self._build()

    def _build(self) -> None:
        th = self.t

        # Banner thông báo khi có nhiệm vụ mới từ Bố/Mẹ
        self.inbox_alert_banner = RoundedCard(
            self, bg_outer=th["bg"], bg_inner=th["accent"], radius=18, pad_x=18, pad_y=12
        )
        ab = self.inbox_alert_banner.body
        ab_left = tk.Frame(ab, bg=th["accent"])
        ab_left.pack(side=tk.LEFT, fill=tk.X, expand=True)
        tk.Label(
            ab_left, text="🔔  THÔNG BÁO MỚI TỪ BỐ/MẸ",
            font=(FONT_FAMILY, 8, "bold"), fg="#e0e7ff", bg=th["accent"],
        ).pack(anchor="w")
        self.lbl_inbox_alert = tk.Label(
            ab_left, text="", font=(FONT_FAMILY, 10, "bold"), fg="#ffffff", bg=th["accent"], anchor="w"
        )
        self.lbl_inbox_alert.pack(anchor="w")
        PillButton(
            ab, text="Xem yêu cầu của Bố/Mẹ", command=lambda: self.set_inbox_filter("parent_task"),
            bg_outer=th["accent"], bg_fill="#ffffff", bg_hover="#eef2ff", fg=th["accent"],
            font=(FONT_FAMILY, 9, "bold"), pad_x=14, height=34,
        ).pack(side=tk.RIGHT, padx=(10, 0))

        self.hdr = tk.Frame(self, bg=th["bg"])
        self.hdr.pack(fill=tk.X, pady=(4, 14))
        PillBadge(
            self.hdr, text="Hộp thư hai chiều & Tiếng nói của em", bg_outer=th["bg"],
            bg_fill=th["indigo_bg"], fg=th["indigo_fg"], font=(FONT_FAMILY, 9, "bold"), pad_x=12, height=24,
        ).pack(anchor="w")
        tk.Label(
            self.hdr, text="Hộp thư Bố/Mẹ ↔ Em",
            font=(FONT_FAMILY, 20, "bold"), fg=th["text"], bg=th["bg"],
        ).pack(anchor="w", pady=(6, 2))
        tk.Label(
            self.hdr,
            text="Xem yêu cầu/nhiệm vụ Bố/Mẹ gửi, gửi phản hồi của em hoặc đề xuất xin thêm giờ / báo chặn nhầm.",
            font=(FONT_FAMILY, 9), fg=th["text_muted"], bg=th["bg"],
        ).pack(anchor="w")

        grid = tk.Frame(self, bg=th["bg"])
        grid.pack(fill=tk.BOTH, expand=True)
        grid.columnconfigure(0, weight=5, uniform="req")
        grid.columnconfigure(1, weight=7, uniform="req")

        # Cột trái: Form gửi đề xuất tới Bố/Mẹ
        form_card = RoundedCard(
            grid, bg_outer=th["bg"], bg_inner=th["card_bg"],
            border_color=th["card_border"], shadow_color=th["card_shadow"], radius=24, pad_x=22, pad_y=20,
        )
        form_card.grid(row=0, column=0, sticky="nsew", padx=(0, 14), pady=(0, 8))
        fb = form_card.body

        tk.Label(fb, text="Gửi đề xuất tới Bố/Mẹ", font=(FONT_FAMILY, 12, "bold"), fg=th["text"], bg=th["card_bg"]).pack(anchor="w", pady=(0, 8))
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

        # Cột phải: Hộp thư 2 chiều (Yêu cầu của Bố/Mẹ + Phản hồi của con & Lịch sử đề xuất)
        inbox_card = RoundedCard(
            grid, bg_outer=th["bg"], bg_inner=th["card_bg"],
            border_color=th["card_border"], shadow_color=th["card_shadow"], radius=24, pad_x=22, pad_y=20, min_height=430,
        )
        inbox_card.grid(row=0, column=1, sticky="nsew", pady=(0, 8))
        ib = inbox_card.body

        inbox_top = tk.Frame(ib, bg=th["card_bg"])
        inbox_top.pack(fill=tk.X, pady=(0, 4))
        tk.Label(inbox_top, text="📬  Hộp thư & Thông báo", font=(FONT_FAMILY, 12, "bold"), fg=th["text"], bg=th["card_bg"]).pack(side=tk.LEFT)
        self.badge_unread = PillBadge(
            inbox_top, text="Không có thông báo mới", bg_outer=th["card_bg"],
            bg_fill=th["mint_bg"], fg=th["mint_fg"], font=(FONT_FAMILY, 8, "bold"), pad_x=10, height=22,
        )
        self.badge_unread.pack(side=tk.RIGHT)

        tk.Label(
            ib,
            text="Lưu trữ đầy đủ yêu cầu/nhiệm vụ của Bố/Mẹ, phản hồi của em và các đề xuất em đã gửi.",
            font=(FONT_FAMILY, 8), fg=th["text_muted"], bg=th["card_bg"], anchor="w",
        ).pack(fill=tk.X, pady=(0, 10))

        # Thanh lọc hộp thư: Tất cả / Từ Bố/Mẹ / Em đã gửi
        filter_row = tk.Frame(ib, bg=th["card_bg"])
        filter_row.pack(fill=tk.X, pady=(0, 12))
        for key, label in (("all", "Tất cả (0)"), ("parent_task", "Từ Bố/Mẹ (0)"), ("child_request", "Em đã gửi (0)")):
            active = key == self._inbox_filter
            btn = PillButton(
                filter_row, text=label, command=lambda k=key: self.set_inbox_filter(k),
                bg_outer=th["card_bg"],
                bg_fill=th["accent"] if active else th["pill_bg"],
                bg_hover=th["accent_hover"] if active else th["card_border"],
                fg="#ffffff" if active else th["text"],
                font=(FONT_FAMILY, 8, "bold"), pad_x=11, height=28, radius=11,
            )
            btn.pack(side=tk.LEFT, padx=(0, 6))
            self._filter_btns[key] = btn

        self.inbox_list = tk.Frame(ib, bg=th["card_bg"])
        self.inbox_list.pack(fill=tk.BOTH, expand=True)

    # ---------- Điều khiển Form & Bộ lọc Hộp thư ----------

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

    def set_inbox_filter(self, kind: str) -> None:
        if kind not in ("all", "parent_task", "child_request"):
            kind = "all"
        self._inbox_filter = kind
        self._update_filter_styles()
        self._last_inbox_sig = ""  # ép vẽ lại danh sách theo bộ lọc mới
        self._render_inbox_items()

    def _update_filter_styles(self) -> None:
        th = self.t
        for key, btn in self._filter_btns.items():
            active = key == self._inbox_filter
            btn.set_colors(
                bg_fill=th["accent"] if active else th["pill_bg"],
                bg_hover=th["accent_hover"] if active else th["card_border"],
                fg="#ffffff" if active else th["text"],
            )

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

    def _handle_complete_task(self, task_id: str, note_entry: tk.Entry) -> None:
        if not self._on_complete_task:
            return
        note = note_entry.get().strip() or None
        self._draft_notes.pop(task_id, None)
        self._last_inbox_sig = ""
        self._on_complete_task(task_id, note)

    def _snapshot_drafts(self) -> None:
        for tid, ent in list(self._note_entries.items()):
            try:
                if ent.winfo_exists():
                    val = ent.get()
                    if val:
                        self._draft_notes[tid] = val
                    else:
                        self._draft_notes.pop(tid, None)
            except Exception:
                pass

    # ---------- Render toàn trang & Hộp thư ----------

    def render(
        self,
        requests: list[dict[str, Any]],
        recent_blocks: list[dict[str, Any]],
        tasks: list[dict[str, Any]] | None = None,
    ) -> None:
        th = self.t
        self._last_requests = list(requests or [])
        self._last_tasks = list(tasks or [])

        # Chip tên miền chặn gần đây cho form báo chặn nhầm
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

        # Cập nhật badge thông báo & bộ đếm bộ lọc
        unread_tasks = sum(1 for t in self._last_tasks if t.get("status") in ("assigned", "rejected"))
        if unread_tasks > 0:
            self.lbl_inbox_alert.configure(
                text=f"Em có {unread_tasks} yêu cầu/nhiệm vụ từ Bố/Mẹ đang chờ thực hiện và phản hồi."
            )
            self.inbox_alert_banner.pack(fill=tk.X, pady=(0, 12), before=self.hdr)
            self.badge_unread.set_text_and_colors(
                f"● {unread_tasks} thông báo mới", bg_outer=th["card_bg"], bg_fill=th["rose_bg"], fg=th["rose_fg"]
            )
        else:
            self.inbox_alert_banner.pack_forget()
            self.badge_unread.set_text_and_colors(
                "Đã xem hết thông báo", bg_outer=th["card_bg"], bg_fill=th["mint_bg"], fg=th["mint_fg"]
            )

        total_all = len(self._last_tasks) + len(self._last_requests)
        self._filter_btns["all"].set_text(f"Tất cả ({total_all})")
        parent_lbl = f"Từ Bố/Mẹ ({len(self._last_tasks)})" + (f" · {unread_tasks} mới" if unread_tasks > 0 else "")
        self._filter_btns["parent_task"].set_text(parent_lbl)
        self._filter_btns["child_request"].set_text(f"Em đã gửi ({len(self._last_requests)})")
        self._update_filter_styles()

        self._render_inbox_items()

    def _render_inbox_items(self) -> None:
        th = self.t
        sig = json.dumps(
            {"f": self._inbox_filter, "t": self._last_tasks, "r": self._last_requests},
            sort_keys=True,
            ensure_ascii=False,
            default=str,
        )
        if sig == self._last_inbox_sig:
            return
        self._last_inbox_sig = sig

        self._snapshot_drafts()
        self._note_entries.clear()
        _clear(self.inbox_list)

        merged: list[dict[str, Any]] = []
        for task in self._last_tasks:
            sort_key = str(task.get("decided_at") or task.get("completed_at") or task.get("created_at") or "")
            merged.append({"_kind": "parent_task", "_sort": sort_key, **task})
        for req in self._last_requests:
            sort_key = str(req.get("decided_at") or req.get("created_at") or "")
            merged.append({"_kind": "child_request", "_sort": sort_key, **req})

        merged.sort(key=lambda item: item["_sort"], reverse=True)
        if self._inbox_filter != "all":
            merged = [item for item in merged if item["_kind"] == self._inbox_filter]

        if not merged:
            empty_msg = {
                "all": "Hộp thư hiện chưa có yêu cầu nào từ Bố/Mẹ hoặc đề xuất của em.",
                "parent_task": "Hiện chưa có yêu cầu/nhiệm vụ nào từ Bố/Mẹ.",
                "child_request": "Em chưa gửi đề xuất nào tới Bố/Mẹ.",
            }[self._inbox_filter]
            tk.Label(
                self.inbox_list, text=empty_msg,
                font=(FONT_FAMILY, 9), fg=th["text_muted"], bg=th["card_bg"], anchor="w",
            ).pack(fill=tk.X, pady=(6, 0))
            return

        for item in merged[:15]:
            if item["_kind"] == "parent_task":
                self._render_parent_task_card(item)
            else:
                self._render_child_request_card(item)

    def _render_parent_task_card(self, task: dict[str, Any]) -> None:
        th = self.t
        st = str(task.get("status") or "assigned")
        needs_action = st in ("assigned", "rejected")
        card_bg = th["indigo_bg"] if (needs_action and th["id"] == "light") else th["soft_item_bg"]
        border_col = th["accent"] if needs_action else th["card_border"]

        tbox = tk.Frame(
            self.inbox_list, bg=card_bg, padx=14, pady=12,
            highlightthickness=1, highlightbackground=border_col,
        )
        tbox.pack(fill=tk.X, pady=(0, 10))

        # Hàng 1: Nhãn hướng "Từ Bố/Mẹ" + thời gian + trạng thái
        top = tk.Frame(tbox, bg=card_bg)
        top.pack(fill=tk.X)
        PillBadge(
            top, text="📥 Từ Bố/Mẹ · Nhiệm vụ", bg_outer=card_bg,
            bg_fill=th["indigo_bg"] if card_bg != th["indigo_bg"] else th["card_bg"],
            fg=th["indigo_fg"], font=(FONT_FAMILY, 8, "bold"), pad_x=8, height=20,
        ).pack(side=tk.LEFT)
        ts_str = _fmt_iso_short(task.get("created_at"))
        if ts_str:
            tk.Label(top, text=ts_str, font=(FONT_FAMILY, 8), fg=th["text_muted"], bg=card_bg).pack(side=tk.LEFT, padx=(8, 0))

        if st == "rewarded":
            s_bg, s_fg = th["mint_bg"], th["mint_fg"]
            st_lbl = f"Đã thưởng +{int(task.get('reward_minutes') or 15)}p"
        elif st == "completed_pending":
            s_bg, s_fg = th["amber_bg"], th["amber_fg"]
            st_lbl = TASK_STATUS_LABELS.get(st, "Chờ Bố/Mẹ xác nhận")
        elif st == "rejected":
            s_bg, s_fg = th["rose_bg"], th["rose_fg"]
            st_lbl = "Cần làm lại"
        else:
            s_bg, s_fg = th["accent"], "#ffffff"
            st_lbl = "Nhiệm vụ mới"

        PillBadge(
            top, text=st_lbl, bg_outer=card_bg, bg_fill=s_bg, fg=s_fg,
            font=(FONT_FAMILY, 8, "bold"), pad_x=9, height=22,
        ).pack(side=tk.RIGHT)

        # Hàng 2: Nội dung yêu cầu của Bố/Mẹ + phần thưởng
        tk.Label(
            tbox, text=str(task.get("title") or "Nhiệm vụ"),
            font=(FONT_FAMILY, 10, "bold"), fg=th["text"], bg=card_bg, anchor="w", justify="left", wraplength=480,
        ).pack(fill=tk.X, pady=(6, 2))
        tk.Label(
            tbox, text=f"Phần thưởng: +{int(task.get('reward_minutes') or 15)} phút dùng máy",
            font=(FONT_FAMILY, 9, "bold"), fg=th["mint_fg"], bg=card_bg, anchor="w",
        ).pack(fill=tk.X)

        # Hàng 3: Lưu trữ phản hồi (response) đã gửi của con
        if task.get("child_note") or task.get("completed_at"):
            resp_box = tk.Frame(tbox, bg=th["card_bg"], padx=10, pady=7, highlightthickness=1, highlightbackground=th["card_border"])
            resp_box.pack(fill=tk.X, pady=(8, 0))
            comp_ts = _fmt_iso_short(task.get("completed_at"))
            hdr_txt = f"💬 Phản hồi của em ({comp_ts}):" if comp_ts else "💬 Phản hồi của em:"
            tk.Label(resp_box, text=hdr_txt, font=(FONT_FAMILY, 8, "bold"), fg=th["accent"], bg=th["card_bg"], anchor="w").pack(fill=tk.X)
            note_txt = str(task.get("child_note") or "Em đã báo hoàn thành nhiệm vụ ạ!")
            tk.Label(resp_box, text=note_txt, font=(FONT_FAMILY, 9), fg=th["text"], bg=th["card_bg"], anchor="w", justify="left", wraplength=460).pack(fill=tk.X, pady=(2, 0))

        # Hàng 4: Phản hồi kết quả của Bố/Mẹ (khi đã duyệt hoặc nhắc làm lại)
        if st == "rewarded":
            dec_ts = _fmt_iso_short(task.get("decided_at"))
            fb_box = tk.Frame(tbox, bg=th["mint_bg"], padx=10, pady=7)
            fb_box.pack(fill=tk.X, pady=(6, 0))
            tk.Label(
                fb_box,
                text=f"✓ Bố/Mẹ đã xác nhận{f' ({dec_ts})' if dec_ts else ''}: Đã cộng thưởng +{int(task.get('reward_minutes') or 15)} phút hôm nay!",
                font=(FONT_FAMILY, 9, "bold"), fg=th["mint_fg"], bg=th["mint_bg"], anchor="w", justify="left", wraplength=460,
            ).pack(fill=tk.X)
        elif st == "rejected":
            dec_ts = _fmt_iso_short(task.get("decided_at"))
            fb_box = tk.Frame(tbox, bg=th["rose_bg"], padx=10, pady=7)
            fb_box.pack(fill=tk.X, pady=(6, 0))
            tk.Label(
                fb_box,
                text=f"↺ Bố/Mẹ phản hồi{f' ({dec_ts})' if dec_ts else ''}: Nhiệm vụ chưa đạt, em hoàn thiện thêm rồi gửi phản hồi lại nhé!",
                font=(FONT_FAMILY, 9), fg=th["rose_fg"], bg=th["rose_bg"], anchor="w", justify="left", wraplength=460,
            ).pack(fill=tk.X)

        # Hàng 5: Ô nhập phản hồi & nút hoàn thành trực tiếp
        if needs_action and task.get("id"):
            tid = str(task["id"])
            act = tk.Frame(tbox, bg=card_bg)
            act.pack(fill=tk.X, pady=(8, 0))
            note_ent = tk.Entry(
                act, font=(FONT_FAMILY, 9), fg=th["text"], bg=th["card_bg"],
                insertbackground=th["text"], relief="flat",
                highlightthickness=1, highlightbackground=th["card_border"], highlightcolor=th["accent"],
            )
            if tid in self._draft_notes:
                note_ent.insert(0, self._draft_notes[tid])
            note_ent.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 8), ipady=5)
            self._note_entries[tid] = note_ent
            PillButton(
                act, text="✓  Gửi phản hồi & Hoàn thành",
                command=lambda t_id=tid, ent=note_ent: self._handle_complete_task(t_id, ent),
                bg_outer=card_bg, bg_fill=th["accent"], bg_hover=th["accent_hover"], fg="#ffffff",
                font=(FONT_FAMILY, 9, "bold"), pad_x=13, height=32, radius=12,
            ).pack(side=tk.RIGHT)

    def _render_child_request_card(self, req: dict[str, Any]) -> None:
        th = self.t
        box = tk.Frame(
            self.inbox_list, bg=th["soft_item_bg"], padx=14, pady=11,
            highlightthickness=1, highlightbackground=th["card_border"],
        )
        box.pack(fill=tk.X, pady=(0, 10))

        top = tk.Frame(box, bg=th["soft_item_bg"])
        top.pack(fill=tk.X)
        PillBadge(
            top, text="📤 Em đã gửi · Đề xuất", bg_outer=th["soft_item_bg"],
            bg_fill=th["pill_bg"], fg=th["text_muted"], font=(FONT_FAMILY, 8, "bold"), pad_x=8, height=20,
        ).pack(side=tk.LEFT)
        ts_str = _fmt_iso_short(req.get("created_at"))
        if ts_str:
            tk.Label(top, text=ts_str, font=(FONT_FAMILY, 8), fg=th["text_muted"], bg=th["soft_item_bg"]).pack(side=tk.LEFT, padx=(8, 0))

        st = str(req.get("status", "pending"))
        s_bg, s_fg = (
            (th["mint_bg"], th["mint_fg"]) if st == "approved"
            else ((th["rose_bg"], th["rose_fg"]) if st == "denied" else (th["amber_bg"], th["amber_fg"]))
        )
        PillBadge(
            top, text=STATUS_LABELS.get(st, st), bg_outer=th["soft_item_bg"], bg_fill=s_bg, fg=s_fg,
            font=(FONT_FAMILY, 8, "bold"), pad_x=9, height=22,
        ).pack(side=tk.RIGHT)

        title = (
            f"⏰ Xin thêm {req.get('minutes') or 15} phút"
            if req.get("type") == "more_time"
            else f"🛡 Báo chặn nhầm: {req.get('subject') or ''}"
        )
        tk.Label(box, text=title, font=(FONT_FAMILY, 10, "bold"), fg=th["text"], bg=th["soft_item_bg"], anchor="w").pack(fill=tk.X, pady=(6, 0))

        if req.get("message"):
            tk.Label(
                box, text=f'Lời nhắn của em: "{req["message"]}"',
                font=(FONT_FAMILY, 9), fg=th["text_muted"], bg=th["soft_item_bg"], anchor="w", justify="left", wraplength=460,
            ).pack(fill=tk.X, pady=(4, 0))

        if req.get("decision_note") or st != "pending":
            dec_ts = _fmt_iso_short(req.get("decided_at"))
            nb_bg = th["mint_bg"] if st == "approved" else th["indigo_bg"]
            nb_fg = th["mint_fg"] if st == "approved" else th["indigo_fg"]
            nb = tk.Frame(box, bg=nb_bg, padx=10, pady=6)
            nb.pack(fill=tk.X, pady=(6, 0))
            note_body = req.get("decision_note") or (
                "Bố/Mẹ đã đồng ý yêu cầu này." if st == "approved" else "Bố/Mẹ chưa đồng ý yêu cầu này."
            )
            tk.Label(
                nb,
                text=f"Phản hồi của Bố/Mẹ{f' ({dec_ts})' if dec_ts else ''}: {note_body}",
                font=(FONT_FAMILY, 9), fg=nb_fg, bg=nb_bg, anchor="w", justify="left", wraplength=460,
            ).pack(fill=tk.X)
