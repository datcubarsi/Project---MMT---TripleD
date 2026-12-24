"""Cửa sổ giải thích lý do khi chặn ứng dụng (F2 — không im lặng, minh bạch với trẻ).

Hiển thị rõ tên ứng dụng, lý do bị chặn bằng tiếng Việt dễ hiểu, thời điểm và nút
mở màn hình minh bạch để trẻ có thể trao đổi hoặc báo chặn nhầm với phụ huynh.
"""
from __future__ import annotations

import argparse
import logging
import subprocess
import sys
import threading
import time
import tkinter as tk
from datetime import datetime
from typing import Any

from ogk_agent.tray_ui.theme import CATEGORY_LABELS, FONT_FAMILY, enable_windows_dpi_awareness
from ogk_agent.tray_ui.widgets import PillBadge, PillButton, RoundedCard

log = logging.getLogger("ogk_agent.block_dialog")

# Chống mở lặp lại quá dày khi trẻ cố bấm mở cùng một ứng dụng liên tục
_COOLDOWN_LOCK = threading.Lock()
_LAST_SHOWN_AT: dict[str, float] = {}


def explain_block_reason(reason: str) -> tuple[str, str]:
    """Dịch mã lý do kỹ thuật thành `(tiêu_đề_ngắn, giải_thích_chi_tiết)` bằng tiếng Việt."""
    raw = (reason or "").strip()
    if raw == "blocked_app_sha256":
        return (
            "Ứng dụng nằm trong danh sách chặn (khớp mã nhận diện SHA-256)",
            "Tệp thực thi này trùng mã băm SHA-256 với một ứng dụng đang bị Bố/Mẹ tạm chặn "
            "(hệ thống vẫn nhận diện chính xác ngay cả khi tệp đã được đổi tên).",
        )
    if raw == "blocked_app_name":
        return (
            "Ứng dụng nằm trong danh sách tạm chặn",
            "Ứng dụng này hiện có trong danh sách không được phép sử dụng theo thỏa ước gia đình.",
        )
    if raw == "not_in_allowlist":
        return (
            "Ứng dụng chưa có trong danh sách cho phép",
            "Máy tính đang bật chế độ chỉ cho phép các ứng dụng được Bố/Mẹ phê duyệt (Allowlist).",
        )
    if raw.startswith("budget_exceeded:"):
        cat = raw.split(":", 1)[1].strip()
        cat_label = CATEGORY_LABELS.get(cat, cat)
        return (
            f"Đã hết ngân sách nhóm {cat_label}",
            f"Nhóm ứng dụng \"{cat_label}\" đã sử dụng hết thời gian cho phép hôm nay. "
            "Em vẫn có thể sử dụng các ứng dụng học tập bình thường hoặc gửi yêu cầu xin thêm giờ tới Bố/Mẹ.",
        )
    if raw == "doh_bypass":
        return (
            "Ngăn vượt rào bộ lọc DNS (DoH)",
            "Trình duyệt đang cố dùng DNS ẩn danh (DNS-over-HTTPS) vượt qua bộ lọc an toàn của OpenPact.",
        )
    if raw.startswith("category:"):
        cat = raw.split(":", 1)[1].strip()
        cat_label = CATEGORY_LABELS.get(cat, cat)
        return (
            f"Nội dung thuộc nhóm {cat_label}",
            f"Nhóm nội dung \"{cat_label}\" đang được Bố/Mẹ thiết lập chặn theo độ tuổi của em.",
        )
    if raw == "blocked_domain":
        return (
            "Trang web nằm trong danh sách chặn",
            "Tên miền này đang bị chặn theo thỏa ước sử dụng máy tính với Bố/Mẹ.",
        )
    return (
        "Bị chặn theo quy tắc an toàn hiện tại",
        f"OpenPact đã áp dụng quy tắc bảo vệ ({raw or 'policy_rule'}). Em có thể mở màn hình minh bạch để xem chi tiết.",
    )


class BlockReasonDialog:
    """Cửa sổ hộp thoại giải thích lý do chặn ứng dụng (Tkinter, luôn nổi trên cùng)."""

    def __init__(
        self,
        app_name: str,
        reason: str,
        *,
        ipc_url: str = "http://127.0.0.1:47831",
        blocked_at: str | None = None,
        auto_close_ms: int | None = None,
    ) -> None:
        enable_windows_dpi_awareness()
        self.app_name = app_name
        self.reason = reason
        self.ipc_url = ipc_url.rstrip("/")
        self.blocked_at = blocked_at or datetime.now().strftime("%H:%M:%S %d/%m/%Y")

        self.root = tk.Tk()
        self.root.title("OpenPact — Thông báo chặn ứng dụng")
        self.root.geometry("540x360")
        self.root.resizable(False, False)
        self.root.configure(bg="#f4f7fc")
        self.root.attributes("-topmost", True)
        self._center_window(540, 360)
        self._build()

        if auto_close_ms and auto_close_ms > 0:
            self.root.after(auto_close_ms, self.root.destroy)

    def _center_window(self, w: int, h: int) -> None:
        try:
            sw = self.root.winfo_screenwidth()
            sh = self.root.winfo_screenheight()
            x = max(0, (sw - w) // 2)
            y = max(0, (sh - h) // 2)
            self.root.geometry(f"{w}x{h}+{x}+{y}")
        except Exception:
            pass

    def _build(self) -> None:
        short_title, detail_text = explain_block_reason(self.reason)

        outer = tk.Frame(self.root, bg="#f4f7fc", padx=20, pady=18)
        outer.pack(fill=tk.BOTH, expand=True)

        card = RoundedCard(
            outer,
            bg_outer="#f4f7fc",
            bg_inner="#ffffff",
            border_color="#e2e8f0",
            shadow_color="#e2e8f0",
            radius=22,
            pad_x=22,
            pad_y=18,
        )
        card.pack(fill=tk.BOTH, expand=True)
        body = card.body

        top = tk.Frame(body, bg="#ffffff")
        top.pack(fill=tk.X, pady=(0, 10))
        PillBadge(
            top,
            text="🛡  OPENPACT — ĐÃ DỪNG ỨNG DỤNG",
            bg_outer="#ffffff",
            bg_fill="#ffe4e6",
            fg="#be123c",
            font=(FONT_FAMILY, 8, "bold"),
            pad_x=10,
            height=24,
        ).pack(side=tk.LEFT)
        tk.Label(
            top,
            text=self.blocked_at,
            font=(FONT_FAMILY, 8),
            fg="#94a3b8",
            bg="#ffffff",
        ).pack(side=tk.RIGHT)

        tk.Label(
            body,
            text=f"Ứng dụng \"{self.app_name}\" vừa được đóng lại",
            font=(FONT_FAMILY, 13, "bold"),
            fg="#0f172a",
            bg="#ffffff",
            anchor="w",
            justify="left",
            wraplength=456,
        ).pack(fill=tk.X, pady=(2, 8))

        reason_box = tk.Frame(
            body,
            bg="#fff1f2",
            padx=12,
            pady=10,
            highlightthickness=1,
            highlightbackground="#fecdd3",
        )
        reason_box.pack(fill=tk.X, pady=(0, 10))
        tk.Label(
            reason_box,
            text=f"Lý do: {short_title}",
            font=(FONT_FAMILY, 9, "bold"),
            fg="#9f1239",
            bg="#fff1f2",
            anchor="w",
            justify="left",
            wraplength=432,
        ).pack(fill=tk.X)
        tk.Label(
            reason_box,
            text=detail_text,
            font=(FONT_FAMILY, 9),
            fg="#475569",
            bg="#fff1f2",
            anchor="w",
            justify="left",
            wraplength=432,
        ).pack(fill=tk.X, pady=(4, 0))

        tk.Label(
            body,
            text="Mọi quy tắc đều công khai minh bạch. Nếu em cần ứng dụng này để học tập, hãy nhấn nút bên dưới để gửi lời nhắn cho Bố/Mẹ.",
            font=(FONT_FAMILY, 8),
            fg="#64748b",
            bg="#ffffff",
            anchor="w",
            justify="left",
            wraplength=456,
        ).pack(fill=tk.X, pady=(0, 14))

        btns = tk.Frame(body, bg="#ffffff")
        btns.pack(fill=tk.X, side=tk.BOTTOM)
        PillButton(
            btns,
            text="Xem quy tắc & Trao đổi Bố/Mẹ",
            command=self._open_transparency,
            bg_outer="#ffffff",
            bg_fill="#e0e7ff",
            bg_hover="#c7d2fe",
            fg="#3730a3",
            font=(FONT_FAMILY, 9, "bold"),
            pad_x=14,
            height=36,
            radius=12,
        ).pack(side=tk.LEFT)
        PillButton(
            btns,
            text="Đã hiểu",
            command=self.root.destroy,
            bg_outer="#ffffff",
            bg_fill="#0f172a",
            bg_hover="#1e293b",
            fg="#ffffff",
            font=(FONT_FAMILY, 9, "bold"),
            pad_x=18,
            height=36,
            radius=12,
        ).pack(side=tk.RIGHT)

    def _open_transparency(self) -> None:
        code = (
            "from ogk_agent.tray_ui.transparency import open_transparency_window; "
            f"open_transparency_window({self.ipc_url!r}, initial_tab=2)"
        )
        try:
            subprocess.Popen([sys.executable, "-c", code])
        except Exception as exc:
            log.debug("Không mở được cửa sổ minh bạch từ block dialog: %s", exc)
        self.root.destroy()

    def run(self) -> None:
        self.root.mainloop()


def show_block_dialog(
    app_name: str,
    reason: str,
    *,
    ipc_url: str = "http://127.0.0.1:47831",
    auto_close_ms: int | None = None,
) -> None:
    BlockReasonDialog(app_name, reason, ipc_url=ipc_url, auto_close_ms=auto_close_ms).run()


def launch_block_dialog_async(
    app_name: str,
    reason: str,
    *,
    ipc_url: str = "http://127.0.0.1:47831",
    cooldown_sec: float = 5.0,
) -> bool:
    """Mở cửa sổ giải thích lý do ở tiến trình con không chặn vòng quét (có chống mở trùng liên tục)."""
    key = f"{(app_name or '').strip().lower()}|{reason}"
    now = time.monotonic()
    with _COOLDOWN_LOCK:
        last = _LAST_SHOWN_AT.get(key, 0.0)
        if now - last < cooldown_sec:
            return False
        _LAST_SHOWN_AT[key] = now
    try:
        subprocess.Popen(
            [
                sys.executable,
                "-m",
                "ogk_agent.tray_ui.block_dialog",
                "--app",
                str(app_name),
                "--reason",
                str(reason),
                "--ipc-url",
                str(ipc_url),
            ]
        )
        return True
    except Exception as exc:
        log.debug("Không mở được cửa sổ giải thích chặn ứng dụng: %s", exc)
        return False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ogk_agent.tray_ui.block_dialog")
    parser.add_argument("--app", required=True, help="Tên ứng dụng vừa bị chặn")
    parser.add_argument("--reason", default="blocked_app_name", help="Mã lý do chặn")
    parser.add_argument("--ipc-url", default="http://127.0.0.1:47831", help="URL Local IPC của Agent")
    parser.add_argument("--auto-close-ms", type=int, default=0, help="Tự đóng sau N ms (tuỳ chọn)")
    ns = parser.parse_args(argv)
    show_block_dialog(
        ns.app,
        ns.reason,
        ipc_url=ns.ipc_url,
        auto_close_ms=(ns.auto_close_ms if ns.auto_close_ms > 0 else None),
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
