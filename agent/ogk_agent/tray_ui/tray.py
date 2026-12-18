"""Cửa sổ ứng dụng và biểu tượng ở góc màn hình dành cho trẻ."""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import os
import queue
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable

# Cho phép mở chạy trực tiếp file này trên Windows
_AGENT_ROOT = str(Path(__file__).resolve().parents[2])
if _AGENT_ROOT not in sys.path:
    sys.path.insert(0, _AGENT_ROOT)

import httpx  # noqa: E402

try:
    from ogk_agent.config import AgentConfig  # noqa: E402
except ImportError:  # Dùng tạm cài đặt mặc định nếu chưa có file cấu hình chính

    @dataclass
    class AgentConfig:  # type: ignore[no-redef]
        """Lưu đường dẫn thư mục chứa dữ liệu mặc định của ứng dụng."""

        data_dir: Path = (
            Path(os.environ.get("OGK_DATA_DIR") or os.environ.get("PROGRAMDATA") or Path.home()) / "OpenGuardKids"
        )

from ogk_agent.tray_ui.transparency import (  # noqa: E402
    _KID_THEME,
    build_transparency_text,
    format_block_explanation,
    format_duration_vi,
    make_mascot_image,
)


def ensure_tray_not_hidden(tray_available: bool) -> None:
    """Bắt buộc phải hiện biểu tượng ở góc màn hình để trẻ luôn biết app đang chạy."""
    if not tray_available:
        raise RuntimeError("Không thể hiển thị biểu tượng khay hệ thống công khai (F5 chống chế độ ẩn). Agent tự dừng.")


def resolve_ipc_token(explicit_token: str | None = None, data_dir: Path | None = None) -> str:
    """Lấy mã xác nhận để cửa sổ gửi và nhận dữ liệu với phần chạy ngầm."""
    if explicit_token:
        return explicit_token.strip()
    env_tok = os.environ.get("OGK_IPC_TOKEN", "").strip()
    if env_tok:
        return env_tok
    base = data_dir or AgentConfig().data_dir
    tok_file = base / "ipc_token.txt"
    if tok_file.exists():
        return tok_file.read_text(encoding="utf-8").strip()
    return ""


def make_tray_icon_image():
    """Vẽ biểu tượng mặt cười hiển thị ở góc dưới màn hình."""
    from PIL import Image, ImageDraw

    img = Image.new("RGBA", (128, 128), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    # Tô nền chuyển từ xanh dương sang tím
    for y in range(128):
        t = y / 127.0
        r = int(56 * (1 - t) + 99 * t)
        g = int(189 * (1 - t) + 102 * t)
        b = int(248 * (1 - t) + 241 * t)
        draw.line([(0, y), (127, y)], fill=(r, g, b, 255))

    # Bo tròn 4 góc cho biểu tượng
    mask = Image.new("L", (128, 128), 0)
    ImageDraw.Draw(mask).rounded_rectangle((4, 4, 123, 123), radius=34, fill=255)
    img.putalpha(mask)

    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle((4, 4, 123, 123), radius=34, outline=(254, 240, 138, 255), width=6)
    # Vẽ khuôn mặt cười ở giữa
    draw.ellipse((24, 26, 104, 106), fill=(255, 251, 235, 255), outline=(52, 211, 153, 255), width=6)
    draw.ellipse((44, 52, 56, 66), fill=(30, 41, 59, 255))
    draw.ellipse((72, 52, 84, 66), fill=(30, 41, 59, 255))
    draw.ellipse((36, 68, 48, 76), fill=(244, 114, 182, 200))
    draw.ellipse((80, 68, 92, 76), fill=(244, 114, 182, 200))
    draw.arc((46, 60, 82, 88), start=15, end=165, fill=(236, 72, 153, 255), width=5)

    return img.resize((64, 64), Image.Resampling.LANCZOS).convert("RGB")


def _bind_button_hover(btn, normal_bg: str, hover_bg: str) -> None:
    """Đổi màu nút khi rê chuột vào hoặc rời khỏi nút."""
    btn.bind("<Enter>", lambda _e: btn.config(bg=hover_bg))
    btn.bind("<Leave>", lambda _e: btn.config(bg=normal_bg))


def _make_kid_card(parent, title: str, bg: str, border: str, title_bg: str, title_fg: str = "#FFFFFF"):
    """Tạo một khung nội dung có thanh tiêu đề màu và viền nổi bật."""
    import tkinter as tk

    outer = tk.Frame(parent, bg=bg, highlightthickness=2, highlightbackground=border, bd=0)
    hdr = tk.Frame(outer, bg=title_bg, padx=10, pady=5)
    hdr.pack(fill="x")
    tk.Label(hdr, text=title, bg=title_bg, fg=title_fg, font=("Segoe UI", 10, "bold")).pack(side="left")
    body = tk.Frame(outer, bg=bg, padx=10, pady=8)
    body.pack(fill="both", expand=True)
    return outer, body


@dataclass
class TrayGuiHandle:
    """Chứa các ô chữ, nút bấm và hàm điều khiển của cửa sổ để dễ cập nhật."""

    root: Any
    notebook: Any
    hdr_badge: Any
    lbl_dns_badge: Any
    lbl_remaining: Any
    lbl_substatus: Any
    prog: Any
    lbl_eye: Any
    btn_eye: Any
    txt_report: Any
    txt_blocks: Any
    req_type_var: Any
    mins_var: Any
    subj_var: Any
    ent_msg: Any
    btn_submit_req: Any
    txt_requests: Any
    txt_trans: Any
    txt_audit: Any
    btn_refresh: Any
    btn_uninstall: Any
    apply_status: Callable[[dict[str, Any]], None]
    refresh_secondary_tabs: Callable[[], None]
    show_notice_popup: Callable[[dict[str, Any]], Any]
    open_window: Callable[[int, str | None], None]
    submit_request: Callable[[], dict[str, Any] | None]
    popup_ref: list[Any]
    txt_tasks: Any = None
    task_var: Any = None
    btn_complete_task: Any = None
    refresh_done: Any = None
    enqueue_ui: Any = None
    drain_ui: Any = None


class TrayApp:
    """Quản lý biểu tượng góc màn hình, cửa sổ 3 trang và hộp thông báo cho trẻ."""

    def __init__(self, ipc_url: str, ipc_token: str | None = None) -> None:
        self.ipc_url = ipc_url.rstrip("/")
        self.ipc_token = resolve_ipc_token(ipc_token)
        self._stop = threading.Event()
        self._last_notice_id: str | None = None

    def _headers(self) -> dict[str, str]:
        """Tạo thông tin xác nhận đi kèm khi hỏi dữ liệu phần chạy ngầm."""
        return {"X-OGK-IPC-Token": self.ipc_token, "Connection": "close"}

    def _refresh_token_from_disk_if_needed(self) -> None:
        """Đọc lại mã xác nhận từ ổ cứng nếu hiện tại chưa có."""
        if not self.ipc_token:
            self.ipc_token = resolve_ipc_token()

    def fetch_status(self) -> dict[str, Any]:
        """Lấy trạng thái mới nhất (giờ còn lại, đang khóa hay mở, thông báo mới)."""
        self._refresh_token_from_disk_if_needed()
        resp = httpx.get(f"{self.ipc_url}/status", headers=self._headers(), timeout=6.0)
        if resp.status_code == 401:
            self.ipc_token = resolve_ipc_token()
            resp = httpx.get(f"{self.ipc_url}/status", headers=self._headers(), timeout=6.0)
        resp.raise_for_status()
        return resp.json()

    def fetch_report(self) -> dict[str, Any]:
        """Lấy thống kê thời gian dùng máy và trang web hôm nay / 7 ngày qua."""
        resp = httpx.get(f"{self.ipc_url}/report", headers=self._headers(), timeout=8.0)
        resp.raise_for_status()
        return resp.json()

    def fetch_audit(self) -> dict[str, Any]:
        """Lấy nhật ký những lần bố mẹ thay đổi cài đặt."""
        resp = httpx.get(f"{self.ipc_url}/audit", headers=self._headers(), timeout=8.0)
        resp.raise_for_status()
        return resp.json()

    def fetch_requests(self) -> list[dict[str, Any]]:
        """Lấy danh sách các lần trẻ xin thêm giờ hoặc báo chặn nhầm."""
        resp = httpx.get(f"{self.ipc_url}/requests", headers=self._headers(), timeout=8.0)
        resp.raise_for_status()
        return resp.json()

    def fetch_tasks(self) -> list[dict[str, Any]]:
        """Lấy danh sách nhiệm vụ bố mẹ giao để trẻ làm lấy giờ thưởng."""
        resp = httpx.get(f"{self.ipc_url}/tasks", headers=self._headers(), timeout=8.0)
        resp.raise_for_status()
        return resp.json()

    def complete_task(self, task_id: str, child_note: str = "") -> dict[str, Any]:
        """Gửi báo cáo lên hệ thống rằng trẻ đã làm xong một nhiệm vụ."""
        resp = httpx.post(
            f"{self.ipc_url}/tasks/complete",
            headers=self._headers(),
            json={"task_id": task_id, "child_note": child_note},
            timeout=6.0,
        )
        resp.raise_for_status()
        return resp.json()

    def send_request(
        self,
        req_type: str,
        minutes: int | None = None,
        subject: str | None = None,
        message: str = "",
    ) -> dict[str, Any]:
        """Gửi yêu cầu xin thêm giờ hoặc báo chặn nhầm tới bố mẹ."""
        resp = httpx.post(
            f"{self.ipc_url}/request",
            headers=self._headers(),
            json={"type": req_type, "minutes": minutes, "subject": subject, "message": message},
            timeout=5.0,
        )
        resp.raise_for_status()
        return resp.json()

    def verify_parent_uninstall(self, email: str, password: str) -> bool:
        """Kiểm tra email và mật khẩu của bố mẹ trước khi cho gỡ ứng dụng."""
        resp = httpx.post(
            f"{self.ipc_url}/verify-parent",
            headers=self._headers(),
            json={"email": email, "password": password},
            timeout=5.0,
        )
        return resp.status_code == 200 and bool(resp.json().get("ok"))

    def build_gui(
        self,
        open_window: bool = True,
        hide_on_close: bool = True,
        show_dialogs: bool = True,
        on_lawful_uninstall_exec: Callable[[str, str], tuple[bool, str]] | None = None,
    ) -> TrayGuiHandle:
        """Tạo toàn bộ giao diện cửa sổ và các nút bấm bên trong."""
        import tkinter as tk
        from tkinter import messagebox, ttk
        from PIL import ImageTk

        root = tk.Tk()
        root.title("OpenGuard Kids — Góc Đồng Hành Của Em")
        root.geometry("880x670")
        root.minsize(740, 560)
        root.configure(bg=_KID_THEME["bg_main"])
        img_refs: list[Any] = []
        root._img_refs = img_refs  # type: ignore[attr-defined]

        if not open_window:
            root.withdraw()

        # Nếu bấm dấu X thì chỉ ẩn cửa sổ xuống góc màn hình chứ không tắt hẳn
        if hide_on_close:
            root.protocol("WM_DELETE_WINDOW", root.withdraw)

        style = ttk.Style()
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.layout("Kid.TNotebook.Tab", [])
        style.configure("Kid.TNotebook", borderwidth=0, background=_KID_THEME["bg_main"], tabmargins=0)
        style.configure("Kid.Horizontal.TProgressbar", troughcolor="#BAE6FD", background="#10B981", thickness=12, borderwidth=0)

        # ==================== THANH TIÊU ĐỀ TRÊN CÙNG ====================
        banner = tk.Canvas(root, height=82, highlightthickness=0, bd=0)
        banner.pack(fill="x")

        mascot_happy = ImageTk.PhotoImage(make_mascot_image(54, "happy"))
        mascot_warn = ImageTk.PhotoImage(make_mascot_image(54, "warning"))
        mascot_lock = ImageTk.PhotoImage(make_mascot_image(54, "locked"))
        img_refs.extend([mascot_happy, mascot_warn, mascot_lock])

        def _paint_banner(_event=None):
            # Vẽ màu nền chuyển sắc và vài hình tròn trang trí cho thanh trên cùng
            banner.delete("grad")
            w = max(banner.winfo_width(), 880)
            h = 82
            steps = 48
            for i in range(steps):
                t = i / max(1, steps - 1)
                r = int(79 * (1 - t) + 14 * t)
                g = int(70 * (1 - t) + 165 * t)
                b = int(229 * (1 - t) + 233 * t)
                x0 = int(w * i / steps)
                x1 = int(w * (i + 1) / steps) + 1
                banner.create_rectangle(x0, 0, x1, h, fill=f"#{r:02x}{g:02x}{b:02x}", outline="", tags="grad")
            # Hình tròn trang trí nhẹ trên nền
            for bx, by, br, col in ((140, 14, 18, "#818CF8"), (390, 62, 22, "#38BDF8"), (570, 18, 14, "#A78BFA")):
                banner.create_oval(bx - br, by - br, bx + br, by + br, fill=col, outline="", stipple="gray50", tags="grad")
            banner.tag_lower("grad")

        banner.bind("<Configure>", _paint_banner)
        banner.create_image(42, 41, image=mascot_happy)
        banner.create_text(82, 28, anchor="w", text="OpenGuard Kids — Góc Đồng Hành Của Em", fill="#FFFFFF", font=("Segoe UI", 14, "bold"))
        banner.create_text(82, 54, anchor="w", text="Học tập an toàn · Vui chơi cân bằng · Minh bạch cùng Bố/Mẹ", fill="#E0F2FE", font=("Segoe UI", 9, "bold"))

        badge_holder = tk.Frame(banner, bg="#0EA5E9")
        badge_holder.place(relx=0.985, rely=0.5, anchor="e")

        lbl_dns_badge = tk.Label(
            badge_holder,
            text="DNS: Đang kiểm tra",
            fg="#065F46",
            bg="#D1FAE5",
            font=("Segoe UI", 9, "bold"),
            padx=10,
            pady=5,
        )
        lbl_dns_badge.pack(side="left", padx=(0, 8))

        hdr_badge = tk.Label(
            badge_holder,
            text="Đang kết nối Service...",
            fg="#0369A1",
            bg="#E0F2FE",
            font=("Segoe UI", 9, "bold"),
            padx=10,
            pady=5,
        )
        hdr_badge.pack(side="left")

        # ==================== 3 NÚT CHUYỂN TRANG (TAB) ====================
        tab_bar = tk.Frame(root, bg=_KID_THEME["bg_main"], padx=14, pady=10)
        tab_bar.pack(fill="x")

        notebook = ttk.Notebook(root, style="Kid.TNotebook")
        notebook.pack(fill="both", expand=True, padx=14, pady=(0, 6))

        tab_meta = [
            ("1. Đồng hồ vui vẻ", "#0EA5E9", "#0284C7", "#E0F2FE", "#0369A1"),
            ("2. Nhắn Bố/Mẹ (NT3)", "#EC4899", "#DB2777", "#FCE7F3", "#BE185D"),
            ("3. Góc Minh bạch (NT1)", "#8B5CF6", "#7C3AED", "#EDE9FE", "#6D28D9"),
        ]
        tab_buttons: list[tk.Button] = []

        def _sync_tab_pills(_event=None):
            # Đổi màu nút trang đang chọn cho nổi bật hơn 2 trang còn lại
            try:
                cur = int(notebook.index("current"))
            except Exception:
                cur = 0
            for idx, btn in enumerate(tab_buttons):
                _, act_bg, _, idle_bg, idle_fg = tab_meta[idx]
                if idx == cur:
                    btn.config(bg=act_bg, fg="#FFFFFF", relief="flat")
                else:
                    btn.config(bg=idle_bg, fg=idle_fg, relief="flat")

        for idx, (label, act_bg, _hov, idle_bg, idle_fg) in enumerate(tab_meta):
            b = tk.Button(
                tab_bar,
                text=label,
                font=("Segoe UI", 10, "bold"),
                bg=idle_bg,
                fg=idle_fg,
                activebackground=act_bg,
                activeforeground="#FFFFFF",
                bd=0,
                padx=16,
                pady=8,
                cursor="hand2",
                command=lambda i=idx: (notebook.select(i), _sync_tab_pills()),
            )
            b.pack(side="left", padx=(0, 8))
            tab_buttons.append(b)

        notebook.bind("<<NotebookTabChanged>>", _sync_tab_pills)

        # ==================== TRANG 1: Đồng hồ, Nhắc nghỉ mắt & Thống kê ====================
        tab_today = tk.Frame(notebook, bg=_KID_THEME["bg_main"])
        notebook.add(tab_today, text="1. Đồng hồ & Hôm nay em đã dùng gì")

        clock_outer, clock_body = _make_kid_card(
            tab_today,
            "Thời gian vui chơi & học tập hôm nay",
            _KID_THEME["sky_bg"],
            _KID_THEME["sky_border"],
            "#0EA5E9",
        )
        clock_outer.pack(fill="x", pady=(0, 10))

        hero_top = tk.Frame(clock_body, bg=_KID_THEME["sky_bg"])
        hero_top.pack(fill="x")

        lbl_mascot_mood = tk.Label(hero_top, image=mascot_happy, bg=_KID_THEME["sky_bg"])
        lbl_mascot_mood.pack(side="left", padx=(0, 14))

        hero_texts = tk.Frame(hero_top, bg=_KID_THEME["sky_bg"])
        hero_texts.pack(side="left", fill="x", expand=True)

        lbl_remaining = tk.Label(
            hero_texts,
            text="Thời gian còn lại: --",
            font=("Segoe UI", 18, "bold"),
            fg="#1E3A8A",
            bg=_KID_THEME["sky_bg"],
        )
        lbl_remaining.pack(anchor="w")

        lbl_substatus = tk.Label(
            hero_texts,
            text="Đang tải trạng thái...",
            font=("Segoe UI", 10),
            fg="#0F172A",
            bg=_KID_THEME["sky_bg"],
        )
        lbl_substatus.pack(anchor="w", pady=(2, 6))

        # Thanh đo phần trăm thời gian đã dùng trong ngày (đổi màu xanh / vàng / đỏ)
        gauge_canvas = tk.Canvas(clock_body, height=18, bg=_KID_THEME["sky_bg"], highlightthickness=0, bd=0)
        gauge_canvas.pack(fill="x", pady=(6, 0))
        prog = ttk.Progressbar(clock_body, orient="horizontal", length=400, mode="determinate", style="Kid.Horizontal.TProgressbar")
        gauge_pct = [0]

        def _paint_gauge(_event=None):
            gauge_canvas.delete("all")
            w = max(gauge_canvas.winfo_width(), 320)
            h = 18
            gauge_canvas.create_rectangle(0, 2, w, h - 2, fill="#BAE6FD", outline="#7DD3FC", width=1)
            pct = max(0, min(100, int(gauge_pct[0])))
            fill_w = int((w - 2) * pct / 100)
            if fill_w > 0:
                fill_col = "#10B981" if pct < 70 else ("#F59E0B" if pct < 90 else "#F43F5E")
                gauge_canvas.create_rectangle(1, 3, max(8, fill_w), h - 3, fill=fill_col, outline="")
            gauge_canvas.create_text(w - 10, h // 2, anchor="e", text=f"{pct}% hạn mức hôm nay", fill="#0F172A", font=("Segoe UI", 8, "bold"))

        gauge_canvas.bind("<Configure>", _paint_gauge)

        # Khung đếm ngược nhắc trẻ nghỉ mắt sau mỗi 20 phút
        eye_outer, eye_body = _make_kid_card(
            tab_today,
            "Nhiệm vụ Bảo Vệ Đôi Mắt 20-20-20 (F3)",
            _KID_THEME["mint_bg"],
            _KID_THEME["mint_border"],
            "#10B981",
        )
        eye_outer.pack(fill="x", pady=(0, 10))

        eye_left_sec = [20 * 60]
        eye_running = [False]
        lbl_eye = tk.Label(
            eye_body,
            text="20:00 — Cứ 20 phút dùng máy hãy nhìn xa 20 giây",
            font=("Segoe UI", 10, "bold"),
            fg=_KID_THEME["mint_title"],
            bg=_KID_THEME["mint_bg"],
        )
        lbl_eye.pack(side="left")

        def _toggle_eye():
            eye_running[0] = not eye_running[0]
            if eye_running[0]:
                btn_eye.config(text="Tạm dừng nghỉ mắt", bg="#F59E0B", activebackground="#D97706")
            else:
                btn_eye.config(text="Bắt đầu nhắc nghỉ mắt", bg="#10B981", activebackground="#059669")

        btn_eye = tk.Button(
            eye_body,
            text="Bắt đầu nhắc nghỉ mắt",
            command=_toggle_eye,
            bg="#10B981",
            fg="#FFFFFF",
            activebackground="#059669",
            activeforeground="#FFFFFF",
            font=("Segoe UI", 9, "bold"),
            bd=0,
            padx=14,
            pady=6,
            cursor="hand2",
        )
        btn_eye.pack(side="right")

        # Chia 2 cột bên dưới: trái xem thống kê, phải xem app/web đang bị khóa
        split_row = tk.Frame(tab_today, bg=_KID_THEME["bg_main"])
        split_row.pack(fill="both", expand=True)
        split_row.columnconfigure(0, weight=3)
        split_row.columnconfigure(1, weight=2)
        split_row.rowconfigure(0, weight=1)

        rep_outer, rep_body = _make_kid_card(
            split_row,
            "Hôm nay & 7 ngày qua (Giống Bố/Mẹ - NT5)",
            _KID_THEME["blue_bg"],
            _KID_THEME["blue_border"],
            "#3B82F6",
        )
        rep_outer.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        txt_report = tk.Text(rep_body, height=8, wrap="word", font=("Consolas", 9), state="disabled", bg="#FFFFFF", fg="#1E293B", bd=0, padx=6, pady=6)
        txt_report.pack(fill="both", expand=True)

        blk_outer, blk_body = _make_kid_card(
            split_row,
            "Trang & App đang tạm nghỉ (NT4)",
            _KID_THEME["coral_bg"],
            _KID_THEME["coral_border"],
            "#F43F5E",
        )
        blk_outer.grid(row=0, column=1, sticky="nsew")
        txt_blocks = tk.Text(blk_body, height=8, wrap="word", font=("Consolas", 9), state="disabled", bg="#FFFFFF", fg="#9F1239", bd=0, padx=6, pady=6)
        txt_blocks.pack(fill="both", expand=True)

        # ==================== TRANG 2: Xin thêm giờ & Báo chặn nhầm ====================
        tab_req = tk.Frame(notebook, bg=_KID_THEME["bg_tab2"])
        notebook.add(tab_req, text="2. Xin thêm giờ / Báo chặn nhầm")

        req_outer, req_body = _make_kid_card(
            tab_req,
            "Gửi lời nhắn tới Bố/Mẹ (NT3)",
            _KID_THEME["pink_bg"],
            _KID_THEME["pink_border"],
            "#EC4899",
        )
        req_outer.pack(fill="x", pady=(0, 10))

        req_type_var = tk.StringVar(value="more_time")
        mins_var = tk.IntVar(value=15)
        subj_var = tk.StringVar(value="")

        type_row = tk.Frame(req_body, bg=_KID_THEME["pink_bg"])
        type_row.pack(fill="x", pady=4)
        tk.Radiobutton(
            type_row,
            text="Xin thêm giờ dùng máy",
            variable=req_type_var,
            value="more_time",
            bg=_KID_THEME["pink_bg"],
            activebackground=_KID_THEME["pink_bg"],
            fg="#831843",
            font=("Segoe UI", 10, "bold"),
            selectcolor="#FFF1F2",
        ).pack(side="left", padx=(0, 20))
        tk.Radiobutton(
            type_row,
            text="Em nghĩ trang/app này bị chặn nhầm",
            variable=req_type_var,
            value="false_block",
            bg=_KID_THEME["pink_bg"],
            activebackground=_KID_THEME["pink_bg"],
            fg="#831843",
            font=("Segoe UI", 10, "bold"),
            selectcolor="#FFF1F2",
        ).pack(side="left")

        detail_row = tk.Frame(req_body, bg=_KID_THEME["pink_bg"])
        detail_row.pack(fill="x", pady=5)
        tk.Label(detail_row, text="Số phút xin thêm:", bg=_KID_THEME["pink_bg"], fg="#831843", font=("Segoe UI", 9, "bold")).pack(side="left")
        ttk.Combobox(detail_row, textvariable=mins_var, values=[15, 30, 45], width=5, state="readonly").pack(side="left", padx=(6, 6))
        for m_val in (15, 30, 45):
            tk.Button(
                detail_row,
                text=f"+{m_val}p",
                command=lambda v=m_val: (req_type_var.set("more_time"), mins_var.set(v)),
                bg="#FBCFE8",
                fg="#9D174D",
                activebackground="#F472B6",
                activeforeground="#FFFFFF",
                font=("Segoe UI", 8, "bold"),
                bd=0,
                padx=8,
                pady=3,
                cursor="hand2",
            ).pack(side="left", padx=(0, 4))

        tk.Label(detail_row, text="  Tên miền / app:", bg=_KID_THEME["pink_bg"], fg="#831843", font=("Segoe UI", 9, "bold")).pack(side="left")
        tk.Entry(detail_row, textvariable=subj_var, width=26, font=("Segoe UI", 9), relief="flat", highlightthickness=1, highlightbackground="#F472B6").pack(side="left", padx=6, fill="x", expand=True, ipady=4)

        msg_row = tk.Frame(req_body, bg=_KID_THEME["pink_bg"])
        msg_row.pack(fill="x", pady=5)
        tk.Label(msg_row, text="Lời nhắn gửi Bố/Mẹ:", bg=_KID_THEME["pink_bg"], fg="#831843", font=("Segoe UI", 9, "bold")).pack(side="left")
        ent_msg = tk.Entry(msg_row, font=("Segoe UI", 10), relief="flat", highlightthickness=1, highlightbackground="#F472B6")
        ent_msg.pack(side="left", padx=6, fill="x", expand=True, ipady=5)

        # Hàng đợi giúp việc chạy nền cập nhật lại chữ và số trên màn hình an toàn
        ui_queue: queue.SimpleQueue[Callable[[], Any]] = queue.SimpleQueue()

        def _enqueue_ui(fn: Callable[[], Any]) -> None:
            if not self._stop.is_set():
                ui_queue.put(fn)

        def _drain_ui_now() -> None:
            while True:
                try:
                    fn = ui_queue.get_nowait()
                except queue.Empty:
                    break
                if not self._stop.is_set():
                    try:
                        fn()
                    except Exception:
                        pass

        def _drain_ui_tick() -> None:
            if self._stop.is_set():
                return
            _drain_ui_now()
            try:
                root.after(40, _drain_ui_tick)
            except Exception:
                pass

        def _set_readonly_text(widget, content: str) -> None:
            widget.config(state="normal")
            widget.delete("1.0", "end")
            widget.insert("1.0", content)
            widget.config(state="disabled")

        refresh_lock = threading.Lock()
        refresh_busy = [False]
        refresh_done = threading.Event()
        refresh_done.set()

        def _refresh_secondary_tabs() -> None:
            # Chạy nền tải lại báo cáo, phản hồi và nhiệm vụ để màn hình không bị đơ
            with refresh_lock:
                if refresh_busy[0]:
                    return
                refresh_busy[0] = True
                refresh_done.clear()

            def _worker():
                try:
                    try:
                        rep = self.fetch_report()
                        apps_lines = "\n".join(f"  • {x['subject']}: {format_duration_vi(x['duration_sec'])}" for x in rep.get("top_apps", [])[:8]) or "  (Chưa có dữ liệu)"
                        doms_lines = "\n".join(f"  • {x['subject']}: {x['count']} lượt" for x in rep.get("top_domains", [])[:8]) or "  (Chưa có dữ liệu)"
                        rep_str = (
                            f"Hôm nay đã dùng: {format_duration_vi(rep.get('today_duration_sec', 0))} | "
                            f"Tổng 7 ngày: {format_duration_vi(rep.get('total_duration_sec', 0))} | "
                            f"Số lần chặn: {rep.get('total_blocked', 0)}\n\n"
                            f"Top ứng dụng:\n{apps_lines}\n\n"
                            f"Top trang web (chỉ tên miền):\n{doms_lines}"
                        )
                    except Exception as e:
                        rep_str = f"Chưa tải được báo cáo: {e}"

                    try:
                        reqs = self.fetch_requests()
                        req_lines = []
                        for r in reqs:
                            lbl = f"Xin thêm {r.get('minutes') or 15}p" if r["type"] == "more_time" else f"Báo chặn nhầm: {r.get('subject')}"
                            note = f" — Bố/Mẹ nhắn: {r['decision_note']}" if r.get("decision_note") else ""
                            req_lines.append(f"[{r['status'].upper()}] {lbl}{note}")
                        req_str = "\n".join(req_lines) or "Em chưa gửi yêu cầu nào."
                    except Exception as e:
                        req_str = f"Chưa tải được lịch sử yêu cầu: {e}"

                    try:
                        aud = self.fetch_audit()
                        aud_lines = [
                            f"{it['ts'][:19]} | {it['action']} | IP={it['ip']}"
                            for it in aud.get("items", [])[:20]
                        ]
                        aud_str = "\n".join(aud_lines) or "Chưa có thay đổi luật nào."
                    except Exception as e:
                        aud_str = f"Chưa tải được nhật ký: {e}"

                    try:
                        tasks = self.fetch_tasks()
                        task_lines = []
                        active_choices = []
                        task_id_map: dict[str, str] = {}
                        for t in tasks:
                            st_lbl = {
                                "assigned": "CHƯA XONG",
                                "completed_pending": "CHỜ DUYỆT",
                                "rewarded": "ĐÃ THƯỞNG",
                                "rejected": "LÀM LẠI",
                            }.get(t["status"], t["status"])
                            task_lines.append(f"[{st_lbl}] {t['title']} (+{t['reward_minutes']}p)")
                            if t["status"] in ("assigned", "rejected"):
                                label = f"{t['title']} (+{t['reward_minutes']}p)"
                                active_choices.append(label)
                                task_id_map[label] = t["id"]
                        task_str = "\n".join(task_lines) or "Chưa có nhiệm vụ thưởng giờ nào."
                    except Exception:
                        active_choices = []
                        task_id_map = {}
                        task_str = "Chưa tải được nhiệm vụ."

                    def _apply():
                        try:
                            if self._stop.is_set():
                                return
                            _set_readonly_text(txt_report, rep_str)
                            _set_readonly_text(txt_requests, req_str)
                            _set_readonly_text(txt_audit, aud_str)
                            _set_readonly_text(txt_tasks, task_str)
                            task_combo_map.clear()
                            task_combo_map.update(task_id_map)
                            cmb_task["values"] = active_choices
                            if active_choices and task_var.get() not in task_id_map:
                                task_var.set(active_choices[0])
                            elif not active_choices:
                                task_var.set("")
                        finally:
                            refresh_done.set()

                    if self._stop.is_set():
                        refresh_done.set()
                    else:
                        _enqueue_ui(_apply)
                finally:
                    with refresh_lock:
                        refresh_busy[0] = False

            threading.Thread(target=_worker, daemon=True).start()

        def _submit_req() -> dict[str, Any] | None:
            # Gửi đơn xin thêm giờ hoặc báo chặn nhầm khi bấm nút
            try:
                rtype = req_type_var.get()
                res = self.send_request(
                    req_type=rtype,
                    minutes=int(mins_var.get()) if rtype == "more_time" else None,
                    subject=subj_var.get().strip() or None if rtype == "false_block" else None,
                    message=ent_msg.get().strip(),
                )
                ent_msg.delete(0, "end")
                if show_dialogs:
                    messagebox.showinfo("Đã gửi yêu cầu", f"Đã gửi tới Bố/Mẹ (Mã: {res.get('id', '')[:8]}).")
                _refresh_secondary_tabs()
                return res
            except Exception as exc:
                if show_dialogs:
                    messagebox.showerror("Chưa gửi được", str(exc))
                return None

        btn_submit_req = tk.Button(
            req_body,
            text="Gửi đề xuất tới Bố/Mẹ",
            command=_submit_req,
            bg="#EC4899",
            fg="#FFFFFF",
            activebackground="#DB2777",
            activeforeground="#FFFFFF",
            font=("Segoe UI", 10, "bold"),
            bd=0,
            padx=18,
            pady=7,
            cursor="hand2",
        )
        btn_submit_req.pack(anchor="e", pady=(6, 0))
        _bind_button_hover(btn_submit_req, "#EC4899", "#DB2777")

        tab2_split = tk.Frame(tab_req, bg=_KID_THEME["bg_tab2"])
        tab2_split.pack(fill="both", expand=True)
        tab2_split.columnconfigure(0, weight=1)
        tab2_split.columnconfigure(1, weight=1)
        tab2_split.rowconfigure(0, weight=1)

        hist_outer, hist_body = _make_kid_card(
            tab2_split,
            "Phản hồi từ Bố/Mẹ",
            _KID_THEME["lavender_bg"],
            _KID_THEME["lavender_border"],
            "#8B5CF6",
        )
        hist_outer.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        txt_requests = tk.Text(hist_body, height=8, wrap="word", font=("Segoe UI", 9), state="disabled", bg="#FFFFFF", fg="#3B0764", bd=0, padx=8, pady=6)
        txt_requests.pack(fill="both", expand=True)

        task_outer, task_body = _make_kid_card(
            tab2_split,
            "Nhiệm vụ thưởng giờ (F1)",
            _KID_THEME["sun_bg"],
            _KID_THEME["sun_border"],
            "#F59E0B",
        )
        task_outer.grid(row=0, column=1, sticky="nsew")
        task_var = tk.StringVar(value="")
        task_combo_map: dict[str, str] = {}
        cmb_task = ttk.Combobox(task_body, textvariable=task_var, values=[], state="readonly")
        cmb_task.pack(fill="x", pady=(0, 6))

        def _complete_selected_task():
            # Gửi xác nhận đã làm xong nhiệm vụ đang chọn
            lbl = task_var.get().strip()
            tid = task_combo_map.get(lbl)
            if not tid:
                if show_dialogs:
                    messagebox.showinfo("Chọn nhiệm vụ", "Hãy chọn một nhiệm vụ chưa hoàn thành trước nhé.")
                return
            try:
                self.complete_task(tid, "Con đã làm xong ạ!")
                if show_dialogs:
                    messagebox.showinfo("Tuyệt vời!", "Đã báo hoàn thành tới Bố/Mẹ để nhận phút thưởng!")
                _refresh_secondary_tabs()
            except Exception as exc:
                if show_dialogs:
                    messagebox.showerror("Chưa gửi được", str(exc))

        btn_complete_task = tk.Button(
            task_body,
            text="Báo con đã hoàn thành!",
            command=_complete_selected_task,
            bg="#F59E0B",
            fg="#FFFFFF",
            activebackground="#D97706",
            activeforeground="#FFFFFF",
            font=("Segoe UI", 9, "bold"),
            bd=0,
            padx=12,
            pady=5,
            cursor="hand2",
        )
        btn_complete_task.pack(anchor="e", pady=(0, 6))
        _bind_button_hover(btn_complete_task, "#F59E0B", "#D97706")
        txt_tasks = tk.Text(task_body, height=6, wrap="word", font=("Segoe UI", 9), state="disabled", bg="#FFFFFF", fg="#78350F", bd=0, padx=8, pady=6)
        txt_tasks.pack(fill="both", expand=True)

        # ==================== TRANG 3: Minh bạch & Nhật ký luật ====================
        tab_trans = tk.Frame(notebook, bg=_KID_THEME["bg_tab3"])
        notebook.add(tab_trans, text="3. Minh bạch & Nhật ký luật")

        trans_outer, trans_body = _make_kid_card(
            tab_trans,
            "Ứng dụng này ghi nhận gì về em? (NT1, NT2)",
            _KID_THEME["mint_bg"],
            _KID_THEME["mint_border"],
            "#10B981",
        )
        trans_outer.pack(fill="x", pady=(0, 10))
        txt_trans = tk.Text(trans_body, height=10, wrap="word", font=("Segoe UI", 9), bg="#FFFFFF", fg="#064E3B", bd=0, padx=8, pady=6)
        txt_trans.insert("1.0", build_transparency_text())
        txt_trans.config(state="disabled")
        txt_trans.pack(fill="x")

        audit_outer, audit_body = _make_kid_card(
            tab_trans,
            "Nhật ký thay đổi luật của Bố/Mẹ (NT5, F4)",
            _KID_THEME["sun_bg"],
            _KID_THEME["sun_border"],
            "#F59E0B",
        )
        audit_outer.pack(fill="both", expand=True)
        txt_audit = tk.Text(audit_body, height=8, wrap="word", font=("Consolas", 9), state="disabled", bg="#FFFFFF", fg="#78350F", bd=0, padx=8, pady=6)
        txt_audit.pack(fill="both", expand=True)

        # ==================== THANH NÚT DƯỚI CÙNG ====================
        footer = tk.Frame(root, bg="#EFF6FF", padx=14, pady=10, highlightthickness=1, highlightbackground="#BFDBFE")
        footer.pack(fill="x")

        def _apply_status(st: dict[str, Any]) -> None:
            # Đưa số giờ còn lại, trạng thái khóa và danh sách chặn mới nhất lên màn hình
            rem = st.get("remaining_sec")
            used = st.get("used_today_sec", 0)
            lim = st.get("daily_limit_sec") or 0
            ver = st.get("policy_version", 0)
            locked = st.get("locked", False)
            reason = st.get("status_reason", "")
            dns_active = st.get("dns_active", False)
            svc_mode = st.get("service_mode", False)

            hdr_badge.config(
                text=("Service SYSTEM" if svc_mode else "Console Agent") + f" · Policy v{ver}" + (" · ĐANG KHÓA" if locked else ""),
                bg="#FFE4E6" if locked else "#E0F2FE",
                fg="#9F1239" if locked else "#0369A1",
            )
            lbl_dns_badge.config(
                text="DNS Proxy 53: BẬT" if dns_active else "DNS Proxy 53: TẮT",
                bg="#D1FAE5" if dns_active else "#FEF3C7",
                fg="#065F46" if dns_active else "#92400E",
            )
            lbl_mascot_mood.config(image=mascot_lock if locked else mascot_happy)
            lbl_remaining.config(
                text=f"Thời gian còn lại: {format_duration_vi(rem)}",
                fg="#BE123C" if locked else "#1E3A8A",
            )
            lbl_substatus.config(text=f"Đã dùng hôm nay: {format_duration_vi(used)} | {reason}")
            pct = min(100, int((used / lim) * 100)) if lim > 0 else 0
            prog["value"] = pct
            gauge_pct[0] = pct
            _paint_gauge()

            blocks = st.get("recent_blocks") or []
            if blocks:
                blk_lines = [f"[{b.get('ts', '--')}] {b.get('subject', '')}\n  ↳ {b.get('reason', '')}" for b in blocks[:12]]
                _set_readonly_text(txt_blocks, "\n".join(blk_lines))
            else:
                _set_readonly_text(txt_blocks, "Tuyệt vời! Chưa có trang hay ứng dụng nào bị tạm khóa.")

        def _refresh_all() -> None:
            # Bấm nút làm mới để tải lại toàn bộ dữ liệu mới nhất
            _refresh_secondary_tabs()
            try:
                st = self.fetch_status()
                _apply_status(st)
            except Exception as exc:
                hdr_badge.config(text="Mất kết nối Service", bg="#FFE4E6", fg="#9F1239")
                lbl_substatus.config(text=f"Chưa kết nối được Local IPC: {exc}")

        btn_refresh = tk.Button(
            footer,
            text="Làm mới báo cáo & nhật ký",
            command=_refresh_all,
            bg="#0EA5E9",
            fg="#FFFFFF",
            activebackground="#0284C7",
            activeforeground="#FFFFFF",
            font=("Segoe UI", 9, "bold"),
            bd=0,
            padx=14,
            pady=6,
            cursor="hand2",
        )
        btn_refresh.pack(side="left")
        _bind_button_hover(btn_refresh, "#0EA5E9", "#0284C7")

        def _lawful_uninstall_dialog():
            # Hộp thoại hỏi tài khoản bố mẹ trước khi cho phép gỡ cài đặt
            from tkinter import simpledialog

            email = simpledialog.askstring("Gỡ cài đặt hợp pháp (F4)", "Nhập Email tài khoản Phụ huynh:", parent=root)
            if not email:
                return
            pwd = simpledialog.askstring("Xác thực Phụ huynh", "Nhập mật khẩu Phụ huynh:", show="*", parent=root)
            if not pwd:
                return
            if not self.verify_parent_uninstall(email.strip(), pwd):
                messagebox.showerror("Từ chối", "Sai thông tin xác thực phụ huynh.")
                return

            if on_lawful_uninstall_exec is not None:
                ok, msg = on_lawful_uninstall_exec(email.strip(), pwd)
                if ok:
                    messagebox.showinfo("Hoàn tất gỡ cài đặt", msg)
                    self._stop.set()
                    root.destroy()
                else:
                    messagebox.showerror("Lỗi gỡ cài đặt", msg)
                return

            try:
                from ogk_agent.service_win import is_user_admin, perform_lawful_uninstall, relaunch_as_admin
            except ImportError as exc:
                messagebox.showerror("Chưa khả dụng", f"Chưa có module ogk_agent.service_win: {exc}")
                return

            if is_user_admin():
                if messagebox.askyesno("Xác minh hợp lệ", "Đã xác thực phụ huynh. Gỡ Windows Service, khôi phục DNS DHCP và đóng ứng dụng ngay?"):
                    ok, msg = perform_lawful_uninstall(email.strip(), pwd)
                    if ok:
                        messagebox.showinfo("Hoàn tất gỡ cài đặt", msg)
                        self._stop.set()
                        root.destroy()
                    else:
                        messagebox.showerror("Chưa hoàn tất", msg)
            else:
                if messagebox.askyesno(
                    "Cần quyền Administrator (UAC)",
                    "Đã xác thực phụ huynh hợp lệ! Mở Bảng điều khiển Quản trị với quyền Administrator (UAC) để khôi phục DNS DHCP và gỡ Windows Service?",
                ):
                    relaunch_as_admin(["-m", "ogk_agent.service_win", "admin-gui"])

        btn_uninstall = tk.Button(
            footer,
            text="Gỡ cài đặt (Phụ huynh)",
            command=_lawful_uninstall_dialog,
            bg="#E2E8F0",
            fg="#334155",
            activebackground="#CBD5E1",
            activeforeground="#0F172A",
            font=("Segoe UI", 9, "bold"),
            bd=0,
            padx=12,
            pady=6,
            cursor="hand2",
        )
        btn_uninstall.pack(side="right")
        _bind_button_hover(btn_uninstall, "#E2E8F0", "#CBD5E1")

        def _open_window(tab_idx: int = 0, prefill_false_block: str | None = None):
            # Mở lại cửa sổ từ góc màn hình và nhảy tới đúng trang cần xem
            def _do():
                root.deiconify()
                root.lift()
                notebook.select(tab_idx)
                _sync_tab_pills()
                if prefill_false_block:
                    req_type_var.set("false_block")
                    subj_var.set(prefill_false_block)
                _refresh_secondary_tabs()

            _enqueue_ui(_do)

        popup_ref: list[Any] = [None]

        def _create_popup_now(notice: dict[str, Any]):
            # Tạo hộp thông báo bật nổi lên màn hình khi bị chặn hoặc sắp hết giờ
            prev = popup_ref[0]
            if prev is not None:
                try:
                    prev.destroy()
                except Exception:
                    pass
            win = tk.Toplevel(root)
            win.title("Thông báo từ OpenGuard Kids (NT4)")
            win.geometry("490x265")
            win.configure(bg=_KID_THEME["bg_main"])
            win.attributes("-topmost", True)
            popup_ref[0] = win

            title = notice.get("title", "Thông báo từ OpenGuard Kids")
            msg = notice.get("message", "")
            kind = notice.get("kind", "info")
            top_bg = "#F43F5E" if kind == "blocked" else ("#F59E0B" if kind in ("warning", "locked") else "#10B981")

            top_bar = tk.Frame(win, bg=top_bg, padx=16, pady=10)
            top_bar.pack(fill="x")
            tk.Label(top_bar, text="Thông báo từ OpenGuard Kids", fg="#FFFFFF", bg=top_bg, font=("Segoe UI", 10, "bold")).pack(side="left")

            content_card = tk.Frame(win, bg="#FFFFFF", padx=14, pady=12, highlightthickness=2, highlightbackground="#FDE68A")
            content_card.pack(fill="both", expand=True, padx=14, pady=12)
            tk.Label(content_card, text=title, font=("Segoe UI", 11, "bold"), fg="#BE123C" if kind == "blocked" else "#1E293B", bg="#FFFFFF", wraplength=420, justify="left").pack(anchor="w", pady=(0, 6))
            tk.Label(content_card, text=msg, font=("Segoe UI", 10), fg="#334155", bg="#FFFFFF", wraplength=420, justify="left").pack(anchor="w")

            btns = tk.Frame(win, bg=_KID_THEME["bg_main"])
            btns.pack(fill="x", padx=14, pady=(0, 12))
            if kind == "blocked":
                def _go_appeal():
                    subj = notice.get("subject", "")
                    win.destroy()
                    root.deiconify()
                    notebook.select(1)
                    _sync_tab_pills()
                    req_type_var.set("false_block")
                    subj_var.set(subj)

                btn_appeal = tk.Button(
                    btns,
                    text="Em nghĩ trang/app này bị chặn nhầm",
                    command=_go_appeal,
                    bg="#EC4899",
                    fg="#FFFFFF",
                    activebackground="#DB2777",
                    activeforeground="#FFFFFF",
                    font=("Segoe UI", 9, "bold"),
                    bd=0,
                    padx=12,
                    pady=6,
                    cursor="hand2",
                )
                btn_appeal.pack(side="left")
                win._btn_appeal = btn_appeal  # type: ignore[attr-defined]

            btn_ok = tk.Button(
                btns,
                text="Đã hiểu",
                command=win.destroy,
                bg="#10B981",
                fg="#FFFFFF",
                activebackground="#059669",
                activeforeground="#FFFFFF",
                font=("Segoe UI", 9, "bold"),
                bd=0,
                padx=16,
                pady=6,
                cursor="hand2",
            )
            btn_ok.pack(side="right")
            win._btn_ok = btn_ok  # type: ignore[attr-defined]
            return win

        def _show_block_popup(notice: dict[str, Any]):
            _enqueue_ui(lambda: _create_popup_now(notice))

        def _ui_tick_1s():
            # Đếm ngược từng giây cho đồng hồ nhắc nghỉ mắt 20-20-20
            if self._stop.is_set():
                return
            if eye_running[0]:
                if eye_left_sec[0] > 0:
                    eye_left_sec[0] -= 1
                else:
                    eye_left_sec[0] = 20 * 60
                    _show_block_popup({
                        "kind": "info",
                        "title": "Nghỉ mắt theo quy tắc 20-20-20!",
                        "message": "Đã 20 phút rồi! Em hãy nhìn ra xa 6 mét trong 20 giây để bảo vệ mắt nhé.",
                    })
                m, s = divmod(eye_left_sec[0], 60)
                lbl_eye.config(text=f"{m:02d}:{s:02d} — Cứ 20 phút dùng máy hãy nhìn xa 20 giây")
            try:
                root.after(1000, _ui_tick_1s)
            except Exception:
                pass

        _sync_tab_pills()
        _paint_banner()
        _paint_gauge()
        try:
            root.after(40, _drain_ui_tick)
            root.after(1000, _ui_tick_1s)
        except Exception:
            pass

        return TrayGuiHandle(
            root=root,
            notebook=notebook,
            hdr_badge=hdr_badge,
            lbl_dns_badge=lbl_dns_badge,
            lbl_remaining=lbl_remaining,
            lbl_substatus=lbl_substatus,
            prog=prog,
            lbl_eye=lbl_eye,
            btn_eye=btn_eye,
            txt_report=txt_report,
            txt_blocks=txt_blocks,
            req_type_var=req_type_var,
            mins_var=mins_var,
            subj_var=subj_var,
            ent_msg=ent_msg,
            btn_submit_req=btn_submit_req,
            txt_requests=txt_requests,
            txt_trans=txt_trans,
            txt_audit=txt_audit,
            btn_refresh=btn_refresh,
            btn_uninstall=btn_uninstall,
            apply_status=_apply_status,
            refresh_secondary_tabs=_refresh_secondary_tabs,
            show_notice_popup=_create_popup_now,
            open_window=_open_window,
            submit_request=_submit_req,
            popup_ref=popup_ref,
            txt_tasks=txt_tasks,
            task_var=task_var,
            btn_complete_task=btn_complete_task,
            refresh_done=refresh_done,
            enqueue_ui=_enqueue_ui,
            drain_ui=lambda: (_drain_ui_now(), root.update()),
        )

    def run(
        self,
        open_window: bool = True,
        start_tray: bool = True,
        on_ready: Callable[[TrayGuiHandle], None] | None = None,
    ) -> None:
        """Chạy biểu tượng góc màn hình, cửa sổ chính và vòng lặp cập nhật dữ liệu."""
        try:
            import pystray
        except Exception as exc:
            ensure_tray_not_hidden(False)
            raise exc

        handle = self.build_gui(open_window=open_window)
        # Tạo biểu tượng và menu chuột phải ở góc màn hình
        icon = pystray.Icon(
            "OpenGuardKids",
            make_tray_icon_image(),
            "OpenGuard Kids — Công cụ đồng hành",
            menu=pystray.Menu(
                pystray.MenuItem("Mở Góc đồng hành của em", lambda: handle.open_window(0, None), default=True),
                pystray.MenuItem("Xin thêm giờ / Báo chặn nhầm (NT3)", lambda: handle.open_window(1, None)),
                pystray.MenuItem("Ứng dụng ghi nhận gì về em (NT1)", lambda: handle.open_window(2, None)),
                pystray.MenuItem("Gỡ cài đặt (Phụ huynh)", lambda: handle.enqueue_ui(handle.btn_uninstall.invoke)),
            ),
        )

        def _poll_ipc_loop():
            # Cứ mỗi 2 giây hỏi phần chạy ngầm một lần để cập nhật đồng hồ và hiện thông báo mới
            time.sleep(0.6)
            if start_tray:
                try:
                    icon.notify("OpenGuard Kids đang đồng hành cùng em.", "OpenGuard Kids")
                except Exception:
                    pass
            while not self._stop.is_set():
                try:
                    st = self.fetch_status()
                    handle.enqueue_ui(lambda data=st: handle.apply_status(data))

                    notice = st.get("last_notice")
                    if notice and notice.get("id") != self._last_notice_id:
                        self._last_notice_id = notice["id"]
                        if start_tray:
                            try:
                                icon.notify(notice.get("message", ""), notice.get("title", "OpenGuard Kids"))
                            except Exception:
                                pass
                        if notice.get("kind") in ("blocked", "warning", "locked"):
                            handle.enqueue_ui(lambda n=notice: handle.show_notice_popup(n))
                except Exception:
                    handle.enqueue_ui(
                        lambda: handle.hdr_badge.config(text="Đang chờ Service OGKAgent...", bg="#FEF3C7", fg="#92400E")
                    )
                time.sleep(2.0)

        if open_window:
            handle.refresh_secondary_tabs()

        if start_tray:
            threading.Thread(target=icon.run, daemon=True).start()
        threading.Thread(target=_poll_ipc_loop, daemon=True).start()

        if on_ready is not None:
            handle.root.after(150, lambda: on_ready(handle))

        try:
            handle.root.mainloop()
        finally:
            self._stop.set()
            try:
                icon.stop()
            except Exception:
                pass


def main(argv: list[str] | None = None) -> int:
    """Hàm chạy chính khi mở chương trình bằng dòng lệnh."""
    parser = argparse.ArgumentParser(description="OpenGuard Kids — Ứng dụng cho Trẻ (Tray UI)")
    parser.add_argument("--ipc-url", default=os.environ.get("OGK_IPC_URL", "http://127.0.0.1:8787"))
    parser.add_argument("--ipc-token", default=None)
    parser.add_argument("--minimized", action="store_true", help="Chỉ hiện icon ở khay hệ thống lúc khởi động")
    args = parser.parse_args(argv)
    TrayApp(args.ipc_url, args.ipc_token).run(open_window=not args.minimized)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
