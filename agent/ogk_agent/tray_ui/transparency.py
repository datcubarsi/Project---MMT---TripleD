"""Màn hình minh bạch cho trẻ (NT3 & NT5): xem rõ quy tắc đang áp dụng và gửi yêu cầu tới phụ huynh.

Giao tiếp với `service.py` qua Local IPC (`http://127.0.0.1:47831`) nên tách biệt an toàn khỏi
`device_key` và token của Windows Service (Session 0).
"""
from __future__ import annotations

import logging
import tkinter as tk
from tkinter import messagebox, ttk
from typing import Any

import httpx

log = logging.getLogger("ogk_agent.transparency")

DAY_NAMES = ("Thứ Hai", "Thứ Ba", "Thứ Tư", "Thứ Năm", "Thứ Sáu", "Thứ Bảy", "Chủ Nhật")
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
    "pending": "Đang chờ bố/mẹ",
    "approved": "Đã duyệt",
    "denied": "Từ chối",
}


def format_duration(seconds: int) -> str:
    sec = max(0, int(seconds))
    mins = sec // 60
    h, m = divmod(mins, 60)
    if h > 0:
        return f"{h} giờ {m:02d} phút"
    return f"{m} phút"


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


class TransparencyWindow:
    """Cửa sổ Tkinter minh bạch quy tắc và tiếng nói của trẻ."""

    def __init__(self, ipc_url: str = "http://127.0.0.1:47831", *, initial_tab: int = 0) -> None:
        self.ipc_url = ipc_url.rstrip("/")
        self.root = tk.Tk()
        self.root.title("OpenPact — Góc Minh Bạch Của Con")
        self.root.geometry("760x560")
        self.root.minsize(680, 480)

        self._build_ui()
        self.notebook.select(initial_tab)
        self.refresh_all()

    def _ipc_get(self, path: str) -> dict[str, Any]:
        with httpx.Client(base_url=self.ipc_url, timeout=4.0) as client:
            resp = client.get(path)
            resp.raise_for_status()
            return resp.json()

    def _ipc_post(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        with httpx.Client(base_url=self.ipc_url, timeout=6.0) as client:
            resp = client.post(path, json=payload)
            data = resp.json()
            if resp.status_code >= 400:
                raise RuntimeError(data.get("error") or f"HTTP {resp.status_code}")
            return data

    def _build_ui(self) -> None:
        header = ttk.Frame(self.root, padding=(12, 10))
        header.pack(fill=tk.X)

        ttk.Label(header, text="OpenPact — Quy tắc sử dụng minh bạch", font=("Segoe UI", 13, "bold")).pack(
            side=tk.LEFT
        )
        ttk.Button(header, text="Làm mới", command=self.refresh_all).pack(side=tk.RIGHT)

        self.notebook = ttk.Notebook(self.root)
        self.notebook.pack(fill=tk.BOTH, expand=True, padx=10, pady=(0, 10))

        self._build_overview_tab()
        self._build_rules_tab()
        self._build_blocks_tab()
        self._build_requests_tab()

    # ---------- Tab 1: Tổng quan & Hạn mức ----------

    def _build_overview_tab(self) -> None:
        tab = ttk.Frame(self.notebook, padding=14)
        self.notebook.add(tab, text="Tổng quan & Thời gian")

        self.lbl_device = ttk.Label(tab, text="Đang kết nối tới dịch vụ OpenPact...", font=("Segoe UI", 10))
        self.lbl_device.pack(anchor=tk.W, pady=(0, 8))

        self.lbl_status = ttk.Label(tab, text="Trạng thái: ...", font=("Segoe UI", 11, "bold"))
        self.lbl_status.pack(anchor=tk.W, pady=(0, 8))

        self.progress = ttk.Progressbar(tab, mode="determinate", maximum=100)
        self.progress.pack(fill=tk.X, pady=(0, 6))

        self.lbl_quota = ttk.Label(tab, text="Thời gian hôm nay: ...", font=("Segoe UI", 10))
        self.lbl_quota.pack(anchor=tk.W, pady=(0, 12))

        ttk.Label(tab, text="Ngân sách theo nhóm nội dung:", font=("Segoe UI", 10, "bold")).pack(anchor=tk.W)
        self.txt_budgets = tk.Text(tab, height=8, state=tk.DISABLED, font=("Segoe UI", 9))
        self.txt_budgets.pack(fill=tk.BOTH, expand=True, pady=(4, 0))

    # ---------- Tab 2: Quy tắc đang áp dụng ----------

    def _build_rules_tab(self) -> None:
        tab = ttk.Frame(self.notebook, padding=14)
        self.notebook.add(tab, text="Quy tắc đang áp dụng")

        self.txt_rules = tk.Text(tab, state=tk.DISABLED, wrap=tk.WORD, font=("Segoe UI", 9))
        scroll = ttk.Scrollbar(tab, command=self.txt_rules.yview)
        self.txt_rules.configure(yscrollcommand=scroll.set)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.txt_rules.pack(fill=tk.BOTH, expand=True)

    # ---------- Tab 3: Lịch sử chặn gần đây ----------

    def _build_blocks_tab(self) -> None:
        tab = ttk.Frame(self.notebook, padding=14)
        self.notebook.add(tab, text="Lịch sử chặn gần đây")

        cols = ("ts", "kind", "subject", "reason")
        self.tree_blocks = ttk.Treeview(tab, columns=cols, show="headings", height=14)
        self.tree_blocks.heading("ts", text="Thời điểm (UTC)")
        self.tree_blocks.heading("kind", text="Loại")
        self.tree_blocks.heading("subject", text="Tên miền / Ứng dụng")
        self.tree_blocks.heading("reason", text="Lý do")
        self.tree_blocks.column("ts", width=155)
        self.tree_blocks.column("kind", width=80)
        self.tree_blocks.column("subject", width=230)
        self.tree_blocks.column("reason", width=210)
        self.tree_blocks.pack(fill=tk.BOTH, expand=True)

        btn_bar = ttk.Frame(tab, padding=(0, 8, 0, 0))
        btn_bar.pack(fill=tk.X)
        ttk.Button(
            btn_bar,
            text="Báo mục đang chọn bị chặn nhầm",
            command=self._prefill_false_block_from_selection,
        ).pack(side=tk.RIGHT)

    # ---------- Tab 4: Tiếng nói của trẻ (POST /requests & GET /requests/mine) ----------

    def _build_requests_tab(self) -> None:
        tab = ttk.Frame(self.notebook, padding=14)
        self.notebook.add(tab, text="Gửi yêu cầu tới Bố/Mẹ")

        form = ttk.LabelFrame(tab, text="Tạo yêu cầu mới", padding=10)
        form.pack(fill=tk.X, pady=(0, 10))

        self.req_type_var = tk.StringVar(value="more_time")
        row0 = ttk.Frame(form)
        row0.pack(fill=tk.X, pady=3)
        ttk.Radiobutton(
            row0, text="Xin thêm giờ sử dụng", variable=self.req_type_var, value="more_time", command=self._toggle_req_fields
        ).pack(side=tk.LEFT, padx=(0, 16))
        ttk.Radiobutton(
            row0, text="Em nghĩ trang này bị chặn nhầm", variable=self.req_type_var, value="false_block", command=self._toggle_req_fields
        ).pack(side=tk.LEFT)

        row1 = ttk.Frame(form)
        row1.pack(fill=tk.X, pady=3)
        ttk.Label(row1, text="Số phút xin thêm (5–120):").pack(side=tk.LEFT)
        self.spin_minutes = ttk.Spinbox(row1, from_=5, to=120, increment=5, width=8)
        self.spin_minutes.set("15")
        self.spin_minutes.pack(side=tk.LEFT, padx=(8, 20))

        ttk.Label(row1, text="Tên miền bị chặn nhầm:").pack(side=tk.LEFT)
        self.ent_domain = ttk.Entry(row1, width=28)
        self.ent_domain.pack(side=tk.LEFT, padx=(8, 0), fill=tk.X, expand=True)

        row2 = ttk.Frame(form)
        row2.pack(fill=tk.X, pady=3)
        ttk.Label(row2, text="Lời nhắn gửi bố/mẹ:").pack(side=tk.LEFT)
        self.ent_msg = ttk.Entry(row2)
        self.ent_msg.pack(side=tk.LEFT, padx=(8, 8), fill=tk.X, expand=True)
        ttk.Button(row2, text="Gửi yêu cầu", command=self._submit_request).pack(side=tk.RIGHT)

        self._toggle_req_fields()

        ttk.Label(tab, text="Lịch sử yêu cầu và phản hồi của bố/mẹ:", font=("Segoe UI", 10, "bold")).pack(
            anchor=tk.W, pady=(4, 4)
        )
        cols = ("created_at", "type", "detail", "status", "note")
        self.tree_reqs = ttk.Treeview(tab, columns=cols, show="headings", height=9)
        self.tree_reqs.heading("created_at", text="Thời điểm")
        self.tree_reqs.heading("type", text="Loại")
        self.tree_reqs.heading("detail", text="Nội dung")
        self.tree_reqs.heading("status", text="Trạng thái")
        self.tree_reqs.heading("note", text="Phản hồi của bố/mẹ")
        self.tree_reqs.column("created_at", width=130)
        self.tree_reqs.column("type", width=105)
        self.tree_reqs.column("detail", width=155)
        self.tree_reqs.column("status", width=110)
        self.tree_reqs.column("note", width=180)
        self.tree_reqs.pack(fill=tk.BOTH, expand=True)

    def _toggle_req_fields(self) -> None:
        if self.req_type_var.get() == "more_time":
            self.spin_minutes.configure(state=tk.NORMAL)
            self.ent_domain.configure(state=tk.DISABLED)
        else:
            self.spin_minutes.configure(state=tk.DISABLED)
            self.ent_domain.configure(state=tk.NORMAL)

    def _prefill_false_block_from_selection(self) -> None:
        sel = self.tree_blocks.selection()
        if not sel:
            messagebox.showinfo("OpenPact", "Hãy chọn một dòng tên miền bị chặn trong danh sách trước nhé.")
            return
        vals = self.tree_blocks.item(sel[0], "values")
        if len(vals) < 3 or vals[1] != "domain":
            messagebox.showinfo("OpenPact", "Chức năng báo chặn nhầm hiện áp dụng cho tên miền web.")
            return
        self.req_type_var.set("false_block")
        self._toggle_req_fields()
        self.ent_domain.delete(0, tk.END)
        self.ent_domain.insert(0, vals[2])
        self.notebook.select(3)

    def _submit_request(self) -> None:
        rtype = self.req_type_var.get()
        msg = self.ent_msg.get().strip() or None
        payload: dict[str, Any] = {"type": rtype, "message": msg}
        if rtype == "more_time":
            try:
                mins = int(self.spin_minutes.get())
                if not (5 <= mins <= 120):
                    raise ValueError
            except ValueError:
                messagebox.showerror("OpenPact", "Số phút xin thêm cần nằm trong khoảng 5 đến 120 phút.")
                return
            payload["minutes"] = mins
        else:
            dom = self.ent_domain.get().strip().lower()
            if not dom:
                messagebox.showerror("OpenPact", "Hãy nhập tên miền bị chặn nhầm (VD: example.edu.vn).")
                return
            payload["subject"] = dom

        try:
            self._ipc_post("/requests", payload)
            messagebox.showinfo("OpenPact", "Đã gửi yêu cầu tới bố/mẹ thành công!")
            self.ent_msg.delete(0, tk.END)
            self.refresh_all()
        except Exception as exc:
            messagebox.showerror("OpenPact", f"Không thể gửi yêu cầu: {exc}")

    # ---------- Làm mới dữ liệu ----------

    @staticmethod
    def _set_text(widget: tk.Text, content: str) -> None:
        widget.configure(state=tk.NORMAL)
        widget.delete("1.0", tk.END)
        widget.insert("1.0", content)
        widget.configure(state=tk.DISABLED)

    def refresh_all(self) -> None:
        try:
            status = self._ipc_get("/status")
            policy = self._ipc_get("/policy")
        except Exception as exc:
            self.lbl_device.configure(text=f"Không kết nối được dịch vụ OGK Agent tại {self.ipc_url} ({exc})")
            return

        # Tab 1
        online_str = "Đang trực tuyến" if status.get("online") else "Đang ngoại tuyến (dùng quy tắc lưu sẵn)"
        dev_name = status.get("device_name") or "Chưa ghép đôi"
        self.lbl_device.configure(
            text=f"Thiết bị: {dev_name}  |  {online_str}  |  Chính sách v{status.get('policy_version', 0)}"
        )

        q = status.get("quota") or {}
        reason = q.get("lock_reason", "")
        status_text = LOCK_REASON_LABELS.get(reason, f"Đang khóa ({reason})") if q.get("locked") else LOCK_REASON_LABELS[""]
        self.lbl_status.configure(text=f"Trạng thái: {status_text}")

        used = int(q.get("used_today_sec", 0))
        limit = int(q.get("limit_sec", 0))
        rem = int(q.get("remaining_sec", 0))
        pct = min(100.0, (used / limit * 100.0)) if limit > 0 else 100.0
        self.progress["value"] = pct
        self.lbl_quota.configure(
            text=f"Đã dùng: {format_duration(used)} / {format_duration(limit)}  (Còn lại: {format_duration(rem)})"
        )

        cat_budgets = q.get("category_budgets") or {}
        if cat_budgets:
            lines = [
                f"• {CATEGORY_LABELS.get(cat, cat)}: đã dùng {format_duration(info['used_sec'])} / "
                f"{format_duration(info['limit_sec'])} (còn {format_duration(info['remaining_sec'])})"
                for cat, info in cat_budgets.items()
            ]
            self._set_text(self.txt_budgets, "\n".join(lines))
        else:
            self._set_text(self.txt_budgets, "Không có giới hạn riêng theo từng nhóm nội dung.")

        # Tab 2
        pdata = policy.get("data") or {}
        lines = [
            f"Phiên bản chính sách: v{policy.get('version', 0)} (cập nhật: {policy.get('updated_at') or 'mặc định'})",
            f"Hạn mức ngày thường (T2–T6): {pdata.get('quota_weekday_min', 90)} phút/ngày",
            f"Hạn mức cuối tuần (T7–CN): {pdata.get('quota_weekend_min', 180)} phút/ngày",
            "",
            "KHUNG GIỜ ĐƯỢC PHÉP SỬ DỤNG TRONG TUẦN:",
        ]
        sched = pdata.get("schedule") or []
        for idx, day_name in enumerate(DAY_NAMES):
            row_str = sched[idx] if idx < len(sched) else ""
            lines.append(f"  - {day_name}: {format_schedule_row(row_str)}")

        blocked_cats = [CATEGORY_LABELS.get(c, c) for c in (pdata.get("blocked_categories") or [])]
        lines += [
            "",
            f"NHÓM WEB ĐANG BỊ CHẶN: {', '.join(blocked_cats) if blocked_cats else 'Không có'}",
            f"TÊN MIỀN BỊ CHẶN ĐÍCH DANH: {', '.join(pdata.get('blocked_domains') or []) or 'Không có'}",
            f"TÊN MIỀN LUÔN CHO PHÉP (BAO GỒM MIỄN CHẶN NT6): {', '.join(pdata.get('allowed_domains') or []) or 'Mặc định NT6'}",
            "",
            f"CHẾ ĐỘ KIỂM SOÁT ỨNG DỤNG: {pdata.get('app_mode', 'blocklist')}",
            "DANH SÁCH QUY TẮC ỨNG DỤNG: "
            + (", ".join(a.get("name", "") for a in (pdata.get("apps") or [])) or "Không có"),
            "",
            f"QUY TẮC KHI MẤT MẠNG: {(pdata.get('offline') or {}).get('mode', 'fail_closed')} "
            f"(tối đa {(pdata.get('offline') or {}).get('max_days', 3)} ngày)",
        ]
        self._set_text(self.txt_rules, "\n".join(lines))

        # Tab 3: Lịch sử chặn gần đây
        for item in self.tree_blocks.get_children():
            self.tree_blocks.delete(item)
        for blk in policy.get("recent_blocks") or []:
            self.tree_blocks.insert("", tk.END, values=(blk["ts"][:19], blk["kind"], blk["subject"], blk["reason"]))

        # Tab 4: Yêu cầu của trẻ
        for item in self.tree_reqs.get_children():
            self.tree_reqs.delete(item)
        try:
            reqs = self._ipc_get("/requests").get("items") or []
            for r in reqs:
                rtype_lbl = "Xin thêm giờ" if r.get("type") == "more_time" else "Báo chặn nhầm"
                detail = f"+{r.get('minutes')} phút" if r.get("type") == "more_time" else (r.get("subject") or "")
                st_lbl = STATUS_LABELS.get(r.get("status", ""), r.get("status", ""))
                self.tree_reqs.insert(
                    "",
                    tk.END,
                    values=(
                        str(r.get("created_at", ""))[:16].replace("T", " "),
                        rtype_lbl,
                        detail,
                        st_lbl,
                        r.get("decision_note") or "",
                    ),
                )
        except Exception:
            pass

    def run(self) -> None:
        self.root.mainloop()


def open_transparency_window(ipc_url: str = "http://127.0.0.1:47831", *, initial_tab: int = 0) -> None:
    win = TransparencyWindow(ipc_url=ipc_url, initial_tab=initial_tab)
    win.run()
