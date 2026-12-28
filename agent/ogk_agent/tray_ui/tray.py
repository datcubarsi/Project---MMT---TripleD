"""Ứng dụng khay hệ thống (System Tray) chạy ở phiên người dùng để hiển thị trạng thái minh bạch cho trẻ.

Tính năng:
- Hiển thị biểu tượng khiên OpenPact đổi màu theo trạng thái (xanh: bình thường, cam: sắp hết giờ, đỏ: đang khóa, xám: ngoại tuyến).
- Tooltip cập nhật liên tục thời gian còn lại trong ngày.
- Hiện thông báo (notification) khi sắp hết giờ, nhận lệnh từ bố/mẹ hoặc có trang/app bị chặn.
- Lối tắt mở màn hình minh bạch (`transparency.py`), xin thêm giờ hoặc báo chặn nhầm.
- Tự động fallback sang mở thẳng cửa sổ minh bạch nếu môi trường chưa cài `pystray`.
"""
from __future__ import annotations

import logging
import subprocess
import sys
import threading
import time
from typing import Any

import httpx
from PIL import Image, ImageDraw

from ogk_agent.tray_ui.block_dialog import launch_block_dialog_async
from ogk_agent.tray_ui.transparency import format_duration, open_transparency_window

log = logging.getLogger("ogk_agent.tray")


def _make_shield_icon(color: str) -> Image.Image:
    """Vẽ biểu tượng OpenPact bo góc sắc nét (2 vòng tròn đan xen + chấm trạng thái) bằng Pillow."""
    scale = 4
    s = 64 * scale
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    # Nền xanh navy bo góc hiện đại + viền trạng thái
    draw.rounded_rectangle((4, 4, s - 5, s - 5), radius=int(s * 0.28), fill="#0f172a", outline=color, width=14)
    stroke = 18
    r = int(s * 0.18)
    cy = s // 2
    cx1 = int(s * 0.41)
    cx2 = int(s * 0.59)
    draw.ellipse((cx1 - r, cy - r, cx1 + r, cy + r), outline="#38bdf8", width=stroke)
    draw.ellipse((cx2 - r, cy - r, cx2 + r, cy + r), outline="#818cf8", width=stroke)
    ir = int(s * 0.065)
    draw.ellipse((s // 2 - ir, cy - ir, s // 2 + ir, cy + ir), fill=color)
    return img.resize((64, 64), Image.Resampling.LANCZOS)


class TrayApp:
    """Quản lý biểu tượng System Tray kết nối tới `service.py` qua Local IPC."""

    def __init__(self, ipc_url: str = "http://127.0.0.1:47831", *, poll_interval_sec: float = 5.0, strict_tray: bool = False) -> None:
        self.ipc_url = ipc_url.rstrip("/")
        self.poll_interval_sec = poll_interval_sec
        self.strict_tray = strict_tray
        self._stop = threading.Event()
        self._icon: Any = None
        self._enrolled: bool = True
        self._status_text = "OpenPact — Đang kết nối..."

    def _launch_transparency(self, initial_tab: int = 0) -> None:
        # Mở cửa sổ Tkinter ở tiến trình con để tránh xung đột vòng lặp UI với pystray
        code = (
            "from ogk_agent.tray_ui.transparency import open_transparency_window; "
            f"open_transparency_window({self.ipc_url!r}, initial_tab={int(initial_tab)})"
        )
        subprocess.Popen([sys.executable, "-c", code])

    def _quick_request_more_time(self, minutes: int = 15) -> None:
        try:
            with httpx.Client(base_url=self.ipc_url, timeout=5.0) as client:
                resp = client.post(
                    "/requests",
                    json={"type": "more_time", "minutes": minutes, "message": "Con xin thêm giờ từ khay hệ thống"},
                )
                if resp.status_code < 400:
                    self._notify("Đã gửi yêu cầu", f"Đã gửi yêu cầu xin thêm {minutes} phút tới bố/mẹ.")
                else:
                    err = resp.json().get("error", f"HTTP {resp.status_code}")
                    self._notify("Không thể gửi yêu cầu", str(err))
        except Exception as exc:
            self._notify("Lỗi kết nối", f"Không kết nối được dịch vụ OpenPact: {exc}")

    def _notify(self, title: str, message: str) -> None:
        if self._icon is not None:
            try:
                self._icon.notify(message, title)
            except Exception as exc:
                log.debug("Không hiện được tray notification: %s", exc)

    def _report_tray_heartbeat(self, *, visible: bool, error: str | None = None, client: httpx.Client | None = None) -> None:
        payload = {"visible": bool(visible), "error": error}
        try:
            if client is not None:
                client.post("/tray/heartbeat", json=payload)
            else:
                with httpx.Client(base_url=self.ipc_url, timeout=2.0) as tmp:
                    tmp.post("/tray/heartbeat", json=payload)
        except Exception:
            pass

    def _poll_loop(self) -> None:
        with httpx.Client(base_url=self.ipc_url, timeout=3.0) as client:
            while not self._stop.is_set():
                try:
                    self._report_tray_heartbeat(visible=(self._icon is not None), error=None, client=client)
                    st = client.get("/status").json()
                    q = st.get("quota") or {}
                    rem = int(q.get("remaining_sec", 0))
                    locked = bool(q.get("locked", False))
                    online = bool(st.get("online", False))

                    in_grace = bool(q.get("in_grace_period", False))
                    grace_rem = int(q.get("grace_remaining_sec", 0))
                    tampered = bool(st.get("policy_tampered", False))
                    enrolled = bool(st.get("enrolled", True))
                    self._enrolled = enrolled
                    if not enrolled:
                        color = "#d97706"  # Cam: chờ nhập mã ghép đôi trên UI
                        self._status_text = "OpenPact — Chưa ghép đôi thiết bị (nhập mã)"
                    elif tampered:
                        color = "#dc2626"  # Đỏ: cảnh báo giả mạo policy
                        self._status_text = "OpenPact — CẢNH BÁO: Chữ ký policy không hợp lệ!"
                    elif locked:
                        color = "#dc2626"  # Đỏ: đang khóa
                        self._status_text = "OpenPact — Thiết bị đang tạm khóa"
                    elif in_grace:
                        color = "#dc2626"  # Đỏ: đang trong 60 giây ân hạn lưu bài
                        self._status_text = f"OpenPact — Hết giờ, còn {grace_rem}s ân hạn lưu bài!"
                    elif not online:
                        color = "#64748b"  # Xám: ngoại tuyến
                        self._status_text = f"OpenPact (Ngoại tuyến) — Còn {format_duration(rem)}"
                    elif rem <= 10 * 60:
                        color = "#d97706"  # Cam: sắp hết giờ (<= 10p)
                        self._status_text = f"OpenPact — Sắp hết giờ (còn {format_duration(rem)})"
                    else:
                        color = "#16a34a"  # Xanh: bình thường
                        self._status_text = f"OpenPact — Còn lại {format_duration(rem)}"

                    if self._icon is not None:
                        self._icon.icon = _make_shield_icon(color)
                        self._icon.title = self._status_text

                    notifs = client.get("/notifications").json().get("items") or []
                    for item in notifs:
                        self._notify(item.get("title", "OpenPact"), item.get("body", ""))
                        # F2: Khi Agent chạy dưới dạng Windows Service (Session 0), Tray ở Session 1 tự bật cửa sổ giải thích lý do chặn
                        if item.get("kind") == "app_blocked" and not item.get("dialog_shown"):
                            launch_block_dialog_async(
                                str(item.get("app") or "Ứng dụng"),
                                str(item.get("reason") or "blocked_app_name"),
                                ipc_url=self.ipc_url,
                            )
                except Exception:
                    self._status_text = "OpenPact — Chưa kết nối được Agent Service"
                    if self._icon is not None:
                        self._icon.icon = _make_shield_icon("#64748b")
                        self._icon.title = self._status_text

                self._stop.wait(timeout=self.poll_interval_sec)

    def run(self) -> None:
        try:
            import pystray  # type: ignore[import-not-found]
        except ImportError:
            self._report_tray_heartbeat(visible=False, error="tray_icon_import_error")
            if self.strict_tray:
                log.error("Không có `pystray` để hiển thị biểu tượng khay hệ thống -> dừng theo quy tắc không chạy ẩn (F5).")
                raise SystemExit(1)
            log.warning("Chưa cài `pystray` -> mở trực tiếp cửa sổ minh bạch Tkinter.")
            open_transparency_window(ipc_url=self.ipc_url)
            return

        menu = pystray.Menu(
            pystray.MenuItem(lambda _item: self._status_text, lambda: None, enabled=False),
            pystray.MenuItem(
                "Ghép đôi thiết bị (Nhập mã)",
                lambda: self._launch_transparency(0),
                visible=lambda _item: not self._enrolled,
            ),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Mở màn hình minh bạch", lambda: self._launch_transparency(0), default=True),
            pystray.MenuItem("Xin thêm 15 phút", lambda: self._quick_request_more_time(15)),
            pystray.MenuItem("Hộp thư & Nhiệm vụ thưởng giờ", lambda: self._launch_transparency(1)),
            pystray.MenuItem("Xem quy tắc & Nhật ký luật", lambda: self._launch_transparency(2)),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Đóng biểu tượng khay", self.stop),
        )
        self._icon = pystray.Icon("OpenPactAgent", _make_shield_icon("#16a34a"), self._status_text, menu)
        poller = threading.Thread(target=self._poll_loop, name="ogk-tray-poller", daemon=True)

        def _on_setup(icon: Any) -> None:
            icon.visible = True
            self._report_tray_heartbeat(visible=True, error=None)
            poller.start()

        reported_error = False
        try:
            self._icon.run(setup=_on_setup)
        except Exception as exc:
            reported_error = True
            self._report_tray_heartbeat(visible=False, error="tray_icon_error")
            log.error("Biểu tượng khay hệ thống gặp lỗi khi hiển thị (%s) -> tự tạm dừng giám sát (F5).", exc)
            if self.strict_tray:
                raise SystemExit(1) from exc
        finally:
            if not reported_error:
                self._report_tray_heartbeat(visible=False, error="tray_closed")
            self._stop.set()
            if poller.is_alive():
                poller.join(timeout=2.0)

    def stop(self) -> None:
        self._stop.set()
        if self._icon is not None:
            self._icon.stop()


def run_tray(ipc_url: str = "http://127.0.0.1:47831", *, strict_tray: bool = False) -> None:
    TrayApp(ipc_url=ipc_url, strict_tray=strict_tray).run()
