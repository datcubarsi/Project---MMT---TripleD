"""Cửa sổ minh bạch cho trẻ (NT3 & NT5) — Khung điều phối chính kết nối Local IPC và 3 trang con.

Các phần chi tiết được tách gọn theo trách nhiệm:
- `theme.py`: bảng màu Sáng/Tối, hằng số nhãn tiếng Việt và tiện ích vẽ biểu tượng.
- `widgets.py`: các widget bo góc tái sử dụng (`RoundedCard`, `PillButton`, `PillBadge`, ...).
- `page_today.py`, `page_requests.py`, `page_rules.py`: 3 trang nội dung tách biệt.
"""
from __future__ import annotations

import logging
import socket
import threading
import tkinter as tk
from tkinter import messagebox
from typing import Any

import httpx
from PIL import ImageTk

from ogk_agent.tray_ui.page_requests import RequestsPage
from ogk_agent.tray_ui.page_rules import TransparencyRulesPage
from ogk_agent.tray_ui.page_today import TodayPage
from ogk_agent.tray_ui.theme import (
    CATEGORY_LABELS,
    DAY_NAMES,
    FONT_FAMILY,
    LOCK_REASON_LABELS,
    STATUS_LABELS,
    THEMES,
    enable_windows_dpi_awareness,
    format_duration,
    format_schedule_row,
    make_openpact_logo_photo,
)
from ogk_agent.tray_ui.widgets import PillBadge, PillButton, RoundedCard, ScrollableFrame

log = logging.getLogger("ogk_agent.transparency")

__all__ = [
    "CATEGORY_LABELS",
    "DAY_NAMES",
    "LOCK_REASON_LABELS",
    "STATUS_LABELS",
    "TransparencyWindow",
    "format_duration",
    "format_schedule_row",
    "open_transparency_window",
]

TAB_TITLES = (
    "Hôm nay em đã dùng gì",
    "Hộp thư / Xin thêm giờ",
    "Minh bạch & Nhật ký luật",
)


class TransparencyWindow:
    """Cửa sổ OpenPact hiện đại, hỗ trợ 2 chế độ màu Sáng/Tối và đồng bộ Local IPC."""

    def __init__(
        self,
        ipc_url: str = "http://127.0.0.1:47831",
        *,
        initial_tab: int = 0,
        demo_data: dict[str, Any] | None = None,
    ) -> None:
        enable_windows_dpi_awareness()
        self.ipc_url = ipc_url.rstrip("/")
        self._demo_data = demo_data
        self._theme_idx = 0
        self._theme_popup: tk.Toplevel | None = None
        self._logo_photo: ImageTk.PhotoImage | None = None
        self._connected = False

        self._last_status: dict[str, Any] = {}
        self._last_policy: dict[str, Any] = {}
        self._last_requests: list[dict[str, Any]] = []
        self._last_tasks: list[dict[str, Any]] = []
        self._last_tamper_popup_key: str = ""
        self._enrolling: bool = False
        self._enroll_server_initialized: bool = False

        self.root = tk.Tk()
        self.root.title("OpenPact — Góc Minh Bạch Của Em")
        self.root.geometry("1220x710")
        self.root.minsize(1100, 620)

        # Tương thích ngược: bản cũ tab 3 là "Gửi yêu cầu" -> chuyển sang tab 1
        self._active_tab = 1 if initial_tab == 3 else min(max(0, initial_tab), 2)

        self._build_shell()
        self._select_tab(self._active_tab)
        self.refresh_all()
        if self._demo_data is None:
            self._trigger_background_sync()
            self._schedule_auto_refresh()

    @property
    def t(self) -> dict[str, str]:
        return THEMES[self._theme_idx]

    # ---------- Giao tiếp Local IPC ----------

    def _ipc_get(self, path: str) -> dict[str, Any]:
        if self._demo_data is not None:
            return self._demo_data.get(path, {})
        with httpx.Client(base_url=self.ipc_url, timeout=4.0) as client:
            resp = client.get(path)
            resp.raise_for_status()
            return resp.json()

    def _ipc_post(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        if self._demo_data is not None:
            if path.startswith("/tasks/") and path.endswith("/complete"):
                tid = path[len("/tasks/"):-len("/complete")].strip("/")
                for item in self._demo_data.setdefault("/tasks", {"items": []})["items"]:
                    if item.get("id") == tid:
                        item["status"] = "completed_pending"
                        item["child_note"] = payload.get("child_note")
                        return item
                return {"id": tid, "status": "completed_pending"}
            item = {
                "created_at": "Hôm nay",
                "type": payload.get("type", "more_time"),
                "minutes": payload.get("minutes"),
                "subject": payload.get("subject"),
                "message": payload.get("message"),
                "status": "pending",
                "decision_note": "",
            }
            self._demo_data.setdefault("/requests", {"items": []})["items"].insert(0, item)
            return item
        with httpx.Client(base_url=self.ipc_url, timeout=6.0) as client:
            resp = client.post(path, json=payload)
            data = resp.json()
            if resp.status_code >= 400:
                raise RuntimeError(data.get("error") or f"HTTP {resp.status_code}")
            return data

    def _schedule_auto_refresh(self) -> None:
        self.root.after(5000, self._on_auto_refresh)

    def _on_auto_refresh(self) -> None:
        self.refresh_all()
        self._schedule_auto_refresh()

    def _trigger_background_sync(self) -> None:
        """Nhờ Agent Service kéo policy mới nhất từ Server về trước khi làm mới giao diện."""
        if self._demo_data is not None:
            return

        def _worker() -> None:
            try:
                with httpx.Client(base_url=self.ipc_url, timeout=3.0) as client:
                    resp = client.post("/sync", json={})
                    if resp.status_code == 200:
                        self.root.after(0, self.refresh_all)
            except Exception:
                pass

        threading.Thread(target=_worker, name="ogk-ui-sync", daemon=True).start()

    def _manual_refresh(self) -> None:
        self.refresh_all()
        self._trigger_background_sync()

    # ---------- Khung Navbar & 3 Trang ----------

    def _build_shell(self) -> None:
        th = self.t
        self._enroll_server_initialized = False
        self.root.configure(bg=th["bg"])
        self.outer = tk.Frame(self.root, bg=th["bg"])
        self.outer.pack(fill=tk.BOTH, expand=True)

        # Thanh điều hướng nổi trên cùng
        nav_wrap = tk.Frame(self.outer, bg=th["bg"], padx=20, pady=12)
        nav_wrap.pack(fill=tk.X)
        nav_card = RoundedCard(
            nav_wrap, bg_outer=th["bg"], bg_inner=th["nav_bg"],
            border_color=th["card_border"], shadow_color=th["card_shadow"], radius=24, pad_x=16, pad_y=10, min_height=62,
        )
        nav_card.pack(fill=tk.X)
        nav = nav_card.body

        # Trái: Logo + OpenPact + badge tên bé
        left = tk.Frame(nav, bg=th["nav_bg"])
        left.pack(side=tk.LEFT)
        self._logo_photo = make_openpact_logo_photo(38)
        try:
            self.root.iconphoto(True, self._logo_photo)
        except Exception:
            pass
        tk.Label(left, image=self._logo_photo, bg=th["nav_bg"]).pack(side=tk.LEFT, padx=(0, 10))
        brand = tk.Frame(left, bg=th["nav_bg"])
        brand.pack(side=tk.LEFT)
        top_b = tk.Frame(brand, bg=th["nav_bg"])
        top_b.pack(anchor="w")
        tk.Label(top_b, text="OpenPact", font=(FONT_FAMILY, 12, "bold"), fg=th["text"], bg=th["nav_bg"]).pack(side=tk.LEFT)
        self.badge_child = PillBadge(top_b, text="bé ngoan", bg_outer=th["nav_bg"], bg_fill=th["mint_bg"], fg=th["mint_fg"], font=(FONT_FAMILY, 8, "bold"), pad_x=9, height=20)
        self.badge_child.pack(side=tk.LEFT, padx=(8, 0))
        tk.Label(brand, text="Minh bạch & Đồng thuận", font=(FONT_FAMILY, 8), fg=th["text_muted"], bg=th["nav_bg"]).pack(anchor="w")

        # Phải: Chọn Sáng/Tối + Làm mới + Trạng thái
        right = tk.Frame(nav, bg=th["nav_bg"])
        right.pack(side=tk.RIGHT)
        self.btn_theme = PillButton(
            right, text=f"{th['icon']} {th['name']} ▾", command=self._toggle_theme_menu,
            bg_outer=th["nav_bg"], bg_fill=th["soft_item_bg"], bg_hover=th["pill_bg"], fg=th["text"],
            border=th["card_border"], font=(FONT_FAMILY, 9, "bold"), pad_x=11, height=34,
        )
        self.btn_theme.pack(side=tk.LEFT, padx=(0, 6))
        PillButton(
            right, text="↻", command=self._manual_refresh,
            bg_outer=th["nav_bg"], bg_fill=th["soft_item_bg"], bg_hover=th["pill_bg"], fg=th["text"],
            border=th["card_border"], font=(FONT_FAMILY, 12, "bold"), pad_x=11, height=34,
        ).pack(side=tk.LEFT, padx=(0, 8))
        self.badge_conn = PillBadge(right, text="● Trực tuyến", bg_outer=th["nav_bg"], bg_fill=th["mint_bg"], fg=th["mint_fg"], font=(FONT_FAMILY, 8, "bold"), pad_x=10, height=28)
        self.badge_conn.pack(side=tk.LEFT)

        # Giữa: Khay chuyển 3 tab bo tròn
        center = tk.Frame(nav, bg=th["nav_bg"])
        center.pack(expand=True)
        holder = RoundedCard(center, bg_outer=th["nav_bg"], bg_inner=th["pill_bg"], radius=20, pad_x=5, pad_y=4, min_height=40, auto_width=True)
        holder.pack()
        self._tab_buttons: list[PillButton] = []
        for idx, title in enumerate(TAB_TITLES):
            btn = PillButton(
                holder.body, text=title, command=lambda i=idx: self._select_tab(i),
                bg_outer=th["pill_bg"], bg_fill=th["pill_bg"], bg_hover=th["nav_bg"], fg=th["text_muted"],
                font=(FONT_FAMILY, 9, "bold"), pad_x=10, height=32,
            )
            btn.pack(side=tk.LEFT, padx=2)
            self._tab_buttons.append(btn)

        # Khung ghép đôi thiết bị (chỉ hiện khi Agent chưa enroll)
        self.enroll_wrap = tk.Frame(self.outer, bg=th["bg"], padx=20, pady=0)
        enroll_card = RoundedCard(
            self.enroll_wrap, bg_outer=th["bg"], bg_inner=th["card_bg"],
            border_color=th["accent"], shadow_color=th["card_shadow"], radius=20, pad_x=18, pad_y=14,
        )
        enroll_card.pack(fill=tk.X, pady=(0, 8))
        eb = enroll_card.body

        eb_top = tk.Frame(eb, bg=th["card_bg"])
        eb_top.pack(fill=tk.X)
        PillBadge(
            eb_top, text="🔗 Thiết bị chưa ghép đôi", bg_outer=th["card_bg"],
            bg_fill=th["amber_bg"], fg=th["amber_fg"], font=(FONT_FAMILY, 8, "bold"), pad_x=10, height=22,
        ).pack(side=tk.LEFT)
        tk.Label(
            eb_top,
            text="Nhập mã ghép đôi 8 ký tự từ Bảng điều khiển Phụ huynh để kết nối thiết bị này với Server.",
            font=(FONT_FAMILY, 9), fg=th["text_muted"], bg=th["card_bg"],
        ).pack(side=tk.LEFT, padx=(10, 0))

        eb_form = tk.Frame(eb, bg=th["card_bg"])
        eb_form.pack(fill=tk.X, pady=(10, 0))

        tk.Label(eb_form, text="Mã 8 ký tự:", font=(FONT_FAMILY, 9, "bold"), fg=th["text"], bg=th["card_bg"]).pack(side=tk.LEFT)
        self.ent_enroll_code = tk.Entry(
            eb_form, width=12, font=("Consolas", 11, "bold"), fg=th["text"], bg=th["soft_item_bg"],
            insertbackground=th["text"], relief="flat", highlightthickness=1,
            highlightbackground=th["card_border"], highlightcolor=th["accent"],
        )
        self.ent_enroll_code.pack(side=tk.LEFT, padx=(6, 14), ipady=5)
        self.ent_enroll_code.bind("<Return>", lambda _e: self._submit_enroll())

        tk.Label(eb_form, text="Tên thiết bị:", font=(FONT_FAMILY, 9, "bold"), fg=th["text"], bg=th["card_bg"]).pack(side=tk.LEFT)
        self.ent_enroll_name = tk.Entry(
            eb_form, width=18, font=(FONT_FAMILY, 9), fg=th["text"], bg=th["soft_item_bg"],
            insertbackground=th["text"], relief="flat", highlightthickness=1,
            highlightbackground=th["card_border"], highlightcolor=th["accent"],
        )
        self.ent_enroll_name.insert(0, (socket.gethostname() or "Windows-PC")[:80])
        self.ent_enroll_name.pack(side=tk.LEFT, padx=(6, 14), ipady=5)

        tk.Label(eb_form, text="Server URL:", font=(FONT_FAMILY, 9, "bold"), fg=th["text"], bg=th["card_bg"]).pack(side=tk.LEFT)
        self.ent_enroll_server = tk.Entry(
            eb_form, width=24, font=("Consolas", 9), fg=th["text"], bg=th["soft_item_bg"],
            insertbackground=th["text"], relief="flat", highlightthickness=1,
            highlightbackground=th["card_border"], highlightcolor=th["accent"],
        )
        self.ent_enroll_server.insert(0, "http://127.0.0.1:8000")
        self.ent_enroll_server.pack(side=tk.LEFT, padx=(6, 14), ipady=5)

        self.btn_enroll_submit = PillButton(
            eb_form, text="Kết nối thiết bị", command=self._submit_enroll,
            bg_outer=th["card_bg"], bg_fill=th["accent"], bg_hover=th["accent_hover"], fg="#ffffff",
            font=(FONT_FAMILY, 9, "bold"), pad_x=16, height=34, radius=12,
        )
        self.btn_enroll_submit.pack(side=tk.RIGHT)

        # Vùng nội dung có cuộn mượt + 3 trang con
        self.scroll = ScrollableFrame(self.outer, bg=th["bg"])
        self.scroll.pack(fill=tk.BOTH, expand=True, padx=14, pady=(0, 10))
        content = tk.Frame(self.scroll.inner, bg=th["bg"], padx=14, pady=4)
        content.pack(fill=tk.BOTH, expand=True)

        self.page_today = TodayPage(content, theme=th, on_open_request=self._open_request_tab)
        self.page_requests = RequestsPage(
            content, theme=th, on_submit=self._submit_request, on_complete_task=self._complete_task
        )
        self.page_rules = TransparencyRulesPage(content, theme=th, on_report_false_block=lambda d: self._open_request_tab("false_block", d))
        self.pages: list[tk.Frame] = [self.page_today, self.page_requests, self.page_rules]

    # ---------- Điều hướng & Menu Sáng/Tối ----------

    def _select_tab(self, idx: int) -> None:
        self._active_tab = idx
        th = self.t
        for i, btn in enumerate(self._tab_buttons):
            active = i == idx
            btn.set_colors(
                bg_outer=th["pill_bg"],
                bg_fill=th["nav_bg"] if active else th["pill_bg"],
                bg_hover=th["nav_bg"],
                fg=th["text"] if active else th["text_muted"],
                border=th["card_border"] if active else "",
            )
        for i, page in enumerate(self.pages):
            if i == idx:
                page.pack(fill=tk.BOTH, expand=True)
            else:
                page.pack_forget()
        self.scroll.canvas.yview_moveto(0.0)

    def _open_request_tab(self, req_type: str, prefill_domain: str = "") -> None:
        if req_type == "inbox":
            self.page_requests.set_inbox_filter("parent_task")
        else:
            self.page_requests.set_req_type(req_type, prefill_domain=prefill_domain)
        self._select_tab(1)

    def _close_theme_menu(self) -> None:
        if self._theme_popup is not None:
            try:
                self._theme_popup.destroy()
            except Exception:
                pass
            self._theme_popup = None

    def _toggle_theme_menu(self) -> None:
        if self._theme_popup is not None and self._theme_popup.winfo_exists():
            self._close_theme_menu()
            return
        th = self.t
        popup = tk.Toplevel(self.root)
        popup.overrideredirect(True)
        popup.configure(bg=th["card_border"])
        popup.attributes("-topmost", True)
        self._theme_popup = popup

        bx = self.btn_theme.winfo_rootx()
        by = self.btn_theme.winfo_rooty() + self.btn_theme.winfo_height() + 6
        popup.geometry(f"170x114+{max(0, bx - 40)}+{by}")

        box = tk.Frame(popup, bg=th["nav_bg"], padx=8, pady=8)
        box.pack(fill=tk.BOTH, expand=True, padx=1, pady=1)
        tk.Label(box, text="CHẾ ĐỘ MÀU", font=(FONT_FAMILY, 8, "bold"), fg=th["text_soft"], bg=th["nav_bg"], anchor="w").pack(fill=tk.X, padx=4, pady=(0, 6))
        for idx, item in enumerate(THEMES):
            active = idx == self._theme_idx
            PillButton(
                box,
                text=f"{item['icon']}  {item['name']}{'   ✓' if active else ''}",
                command=lambda i=idx: self._set_theme(i),
                bg_outer=th["nav_bg"],
                bg_fill=th["indigo_bg"] if active else th["nav_bg"],
                bg_hover=th["pill_bg"],
                fg=th["indigo_fg"] if active else th["text"],
                font=(FONT_FAMILY, 9, "bold" if active else "normal"),
                pad_x=10,
                height=32,
                radius=10,
                expand_width=True,
            ).pack(fill=tk.X, pady=2)

        popup.bind("<FocusOut>", lambda _e: self._close_theme_menu())
        popup.focus_set()

    def _set_theme(self, idx: int) -> None:
        self._close_theme_menu()
        if idx == self._theme_idx:
            return
        self._theme_idx = idx % len(THEMES)
        cur_tab = self._active_tab
        self.outer.destroy()
        self._build_shell()
        self._select_tab(cur_tab)
        self._render_all()

    # ---------- Nạp dữ liệu, Ghép đôi & Gửi yêu cầu ----------

    def _submit_enroll(self) -> None:
        if self._enrolling:
            return
        code = self.ent_enroll_code.get().strip().upper()
        if len(code) < 6:
            messagebox.showerror("OpenPact", "Em hoặc Bố/Mẹ hãy nhập đủ mã ghép đôi 8 ký tự nhé.", parent=self.root)
            self.ent_enroll_code.focus_set()
            return
        device_name = self.ent_enroll_name.get().strip() or None
        server_url = self.ent_enroll_server.get().strip() or None

        self._enrolling = True
        self.btn_enroll_submit.set_text("Đang kết nối...")

        def _worker() -> None:
            try:
                if self._demo_data is not None:
                    self._demo_data.setdefault("/status", {})["enrolled"] = True
                    err_msg = None
                else:
                    with httpx.Client(base_url=self.ipc_url, timeout=12.0) as client:
                        resp = client.post(
                            "/enroll",
                            json={"code": code, "device_name": device_name, "server_url": server_url},
                        )
                        data = resp.json()
                        if resp.status_code >= 400:
                            err_msg = str(data.get("error") or f"HTTP {resp.status_code}")
                        else:
                            err_msg = None
            except Exception as exc:
                err_msg = str(exc)

            def _done() -> None:
                self._enrolling = False
                self.btn_enroll_submit.set_text("Kết nối thiết bị")
                if err_msg:
                    messagebox.showerror("OpenPact — Ghép đôi thất bại", err_msg, parent=self.root)
                else:
                    self.ent_enroll_code.delete(0, tk.END)
                    messagebox.showinfo(
                        "OpenPact",
                        "Ghép đôi thiết bị thành công! Chính sách từ Bố/Mẹ đã được đồng bộ.",
                        parent=self.root,
                    )
                    self.refresh_all()
                    self._trigger_background_sync()

            self.root.after(0, _done)

        threading.Thread(target=_worker, name="ogk-ui-enroll", daemon=True).start()

    def _submit_request(self, payload: dict[str, Any]) -> None:
        try:
            self._ipc_post("/requests", payload)
            messagebox.showinfo("OpenPact", "Đã gửi đề xuất tới Bố/Mẹ thành công!")
            self.refresh_all()
        except Exception as exc:
            messagebox.showerror("OpenPact", f"Chưa gửi được yêu cầu: {exc}")

    def _complete_task(self, task_id: str, child_note: str | None) -> None:
        try:
            self._ipc_post(f"/tasks/{task_id}/complete", {"child_note": child_note})
            messagebox.showinfo("OpenPact", "Đã báo hoàn thành! Chờ Bố/Mẹ xác nhận để nhận phút thưởng nhé.")
            self.refresh_all()
        except Exception as exc:
            messagebox.showerror("OpenPact", f"Chưa gửi được xác nhận hoàn thành: {exc}")

    def refresh_all(self) -> None:
        try:
            self._last_status = self._ipc_get("/status")
            self._last_policy = self._ipc_get("/policy")
            try:
                self._last_requests = self._ipc_get("/requests").get("items") or []
            except Exception:
                self._last_requests = []
            try:
                self._last_tasks = self._ipc_get("/tasks").get("items") or []
            except Exception:
                self._last_tasks = []
            self._connected = True
        except Exception:
            self._connected = False
        self._render_all()

    def _render_all(self) -> None:
        th = self.t
        status = self._last_status or {}
        policy = self._last_policy or {}
        q = status.get("quota") or {}

        dev_name = status.get("device_name") or "bé ngoan"
        self.badge_child.set_text_and_colors(dev_name, bg_outer=th["nav_bg"], bg_fill=th["mint_bg"], fg=th["mint_fg"])

        if not self._connected:
            self.badge_conn.set_text_and_colors("● Chưa kết nối", bg_outer=th["nav_bg"], bg_fill=th["pill_bg"], fg=th["text_muted"])
            self.enroll_wrap.pack_forget()
        elif not status.get("enrolled", True):
            self.badge_conn.set_text_and_colors("● Chưa ghép đôi", bg_outer=th["nav_bg"], bg_fill=th["amber_bg"], fg=th["amber_fg"])
            if not self._enroll_server_initialized and status.get("server_url"):
                self.ent_enroll_server.delete(0, tk.END)
                self.ent_enroll_server.insert(0, str(status["server_url"]))
                self._enroll_server_initialized = True
            self.enroll_wrap.pack(fill=tk.X, before=self.scroll)
        elif q.get("locked"):
            self.badge_conn.set_text_and_colors("● Đang tạm khóa", bg_outer=th["nav_bg"], bg_fill=th["rose_bg"], fg=th["rose_fg"])
            self.enroll_wrap.pack_forget()
        elif status.get("online"):
            self.badge_conn.set_text_and_colors(f"● Trực tuyến · v{status.get('policy_version', 0)}", bg_outer=th["nav_bg"], bg_fill=th["mint_bg"], fg=th["mint_fg"])
            self.enroll_wrap.pack_forget()
        else:
            self.badge_conn.set_text_and_colors("● Ngoại tuyến", bg_outer=th["nav_bg"], bg_fill=th["amber_bg"], fg=th["amber_fg"])
            self.enroll_wrap.pack_forget()

        unread_tasks = sum(1 for t in self._last_tasks if t.get("status") in ("assigned", "rejected"))
        if len(self._tab_buttons) > 1:
            tab1_label = f"Hộp thư / Xin thêm giờ ({unread_tasks})" if unread_tasks > 0 else "Hộp thư / Xin thêm giờ"
            self._tab_buttons[1].set_text(tab1_label)

        self.page_today.render(status, policy, self._last_tasks)
        self.page_requests.render(self._last_requests, policy.get("recent_blocks") or [], self._last_tasks)
        self.page_rules.render(policy)

        tamper_alert = policy.get("tamper_alert") or status.get("tamper_alert")
        if (policy.get("policy_tampered") or status.get("policy_tampered")) and isinstance(tamper_alert, dict):
            fields = ",".join(str(f) for f in (tamper_alert.get("changed_fields") or []))
            key = f"{tamper_alert.get('detected_at', '')}|{tamper_alert.get('tampered_version', '')}|{fields}"
            if key != self._last_tamper_popup_key:
                self._last_tamper_popup_key = key
                msg = str(
                    tamper_alert.get("message")
                    or "Phát hiện có người đã chỉnh sửa policy không hợp lệ (chữ ký HMAC không khớp)!"
                )
                self.root.after(
                    120,
                    lambda m=msg: messagebox.showwarning(
                        "OpenPact — Cảnh báo bảo mật",
                        f"{m}\n\nỨng dụng vẫn giữ nguyên chính sách hợp lệ gần nhất và không hiển thị thay đổi trái phép.",
                        parent=self.root,
                    ),
                )
        else:
            self._last_tamper_popup_key = ""

    def run(self) -> None:
        self.root.mainloop()


def open_transparency_window(
    ipc_url: str = "http://127.0.0.1:47831",
    *,
    initial_tab: int = 0,
    demo_data: dict[str, Any] | None = None,
) -> None:
    TransparencyWindow(ipc_url=ipc_url, initial_tab=initial_tab, demo_data=demo_data).run()
