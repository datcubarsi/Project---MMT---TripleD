"""Các thành phần giao diện bo góc tái sử dụng cho OpenPact Desktop (Tkinter Canvas)."""
from __future__ import annotations

import tkinter as tk
from typing import Any, Callable

from ogk_agent.tray_ui.theme import FONT_FAMILY


def draw_rounded_rect(
    canvas: tk.Canvas,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    r: float,
    **kwargs: Any,
) -> int:
    r = min(r, max(0.0, (x2 - x1) / 2.0), max(0.0, (y2 - y1) / 2.0))
    pts = [
        x1 + r, y1,
        x2 - r, y1,
        x2, y1,
        x2, y1 + r,
        x2, y2 - r,
        x2, y2,
        x2 - r, y2,
        x1 + r, y2,
        x1, y2,
        x1, y2 - r,
        x1, y1 + r,
        x1, y1,
    ]
    return canvas.create_polygon(pts, smooth=True, splinesteps=20, **kwargs)


class RoundedCard(tk.Canvas):
    """Thẻ bo góc mềm có viền nhẹ và bóng đổ nhẹ (phong cách Soft-Bento)."""

    def __init__(
        self,
        parent: tk.Widget,
        *,
        bg_outer: str,
        bg_inner: str,
        border_color: str = "",
        shadow_color: str = "",
        radius: int = 22,
        pad_x: int = 20,
        pad_y: int = 18,
        min_height: int = 0,
        auto_width: bool = False,
    ) -> None:
        super().__init__(parent, bg=bg_outer, highlightthickness=0, bd=0)
        self._bg_inner = bg_inner
        self._border_color = border_color
        self._shadow_color = shadow_color
        self._radius = radius
        self._pad_x = pad_x
        self._pad_y = pad_y
        self._min_height = min_height
        self._auto_width = auto_width
        self._shadow_offset = 3 if shadow_color else 0

        self.body = tk.Frame(self, bg=bg_inner)
        self._win_id = self.create_window(pad_x, pad_y, window=self.body, anchor="nw")
        self.body.bind("<Configure>", self._on_body_configure)
        self.bind("<Configure>", self._on_canvas_configure)

    def _on_body_configure(self, _event: tk.Event | None = None) -> None:
        req_h = self.body.winfo_reqheight() + self._pad_y * 2 + self._shadow_offset
        target_h = max(self._min_height, req_h)
        if abs(self.winfo_height() - target_h) > 1 or int(float(self.cget("height") or 0)) != target_h:
            self.configure(height=target_h)
        if self._auto_width:
            req_w = self.body.winfo_reqwidth() + self._pad_x * 2 + 4
            if int(float(self.cget("width") or 0)) != req_w:
                self.configure(width=req_w)
        self._redraw()

    def _on_canvas_configure(self, event: tk.Event) -> None:
        if not self._auto_width:
            inner_w = max(40, event.width - self._pad_x * 2 - 2)
            self.itemconfigure(self._win_id, width=inner_w)
        self._redraw()

    def _redraw(self) -> None:
        self.delete("card_bg")
        w, h = self.winfo_width(), self.winfo_height()
        if w < 10 or h < 10:
            return
        sh = self._shadow_offset
        if self._shadow_color:
            draw_rounded_rect(self, 2, 3, w - 2, h - 1, self._radius, fill=self._shadow_color, outline="", tags="card_bg")
        draw_rounded_rect(
            self,
            1,
            1,
            w - 2,
            h - 1 - sh,
            self._radius,
            fill=self._bg_inner,
            outline=self._border_color,
            width=1 if self._border_color else 0,
            tags="card_bg",
        )
        self.tag_lower("card_bg")


class PillButton(tk.Canvas):
    """Nút bấm bo tròn (pill) có hiệu ứng rê chuột."""

    def __init__(
        self,
        parent: tk.Widget,
        *,
        text: str,
        command: Callable[[], None],
        bg_outer: str,
        bg_fill: str,
        bg_hover: str,
        fg: str,
        border: str = "",
        font: tuple[Any, ...] = (FONT_FAMILY, 10, "bold"),
        pad_x: int = 18,
        height: int = 38,
        radius: int | None = None,
        expand_width: bool = False,
    ) -> None:
        self._text = text
        self._command = command
        self._bg_fill = bg_fill
        self._bg_hover = bg_hover
        self._fg = fg
        self._border = border
        self._font = font
        self._pad_x = pad_x
        self._radius = radius if radius is not None else height // 2
        self._expand = expand_width
        self._hovered = False

        super().__init__(parent, bg=bg_outer, height=height, highlightthickness=0, bd=0, cursor="hand2")
        self._update_min_width()
        self.bind("<Configure>", lambda _e: self._draw())
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<ButtonRelease-1>", lambda _e: self._command() if self._command else None)

    def _update_min_width(self) -> None:
        if self._expand:
            return
        tmp = self.create_text(0, 0, text=self._text, font=self._font)
        bbox = self.bbox(tmp)
        self.delete(tmp)
        tw = (bbox[2] - bbox[0]) if bbox else len(self._text) * 8
        self.configure(width=int(tw + self._pad_x * 2))

    def set_text(self, text: str) -> None:
        self._text = text
        self._update_min_width()
        self._draw()

    def set_colors(
        self,
        *,
        bg_outer: str | None = None,
        bg_fill: str | None = None,
        bg_hover: str | None = None,
        fg: str | None = None,
        border: str | None = None,
    ) -> None:
        if bg_outer is not None:
            self.configure(bg=bg_outer)
        if bg_fill is not None:
            self._bg_fill = bg_fill
        if bg_hover is not None:
            self._bg_hover = bg_hover
        if fg is not None:
            self._fg = fg
        if border is not None:
            self._border = border
        self._draw()

    def _on_enter(self, _e: tk.Event) -> None:
        self._hovered = True
        self._draw()

    def _on_leave(self, _e: tk.Event) -> None:
        self._hovered = False
        self._draw()

    def _draw(self) -> None:
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        if w < 6 or h < 6:
            return
        fill = self._bg_hover if self._hovered else self._bg_fill
        draw_rounded_rect(
            self, 1, 1, w - 2, h - 2, self._radius,
            fill=fill, outline=self._border, width=1 if self._border else 0,
        )
        self.create_text(w / 2.0, h / 2.0, text=self._text, fill=self._fg, font=self._font)


class PillBadge(tk.Canvas):
    """Nhãn bo tròn nhỏ (VD: `bé dương`, `Còn 2g 10p`, `Đang chờ duyệt`)."""

    def __init__(
        self,
        parent: tk.Widget,
        *,
        text: str,
        bg_outer: str,
        bg_fill: str,
        fg: str,
        font: tuple[Any, ...] = (FONT_FAMILY, 9, "bold"),
        pad_x: int = 11,
        height: int = 24,
    ) -> None:
        self._text = text
        self._bg_fill = bg_fill
        self._fg = fg
        self._font = font
        self._pad_x = pad_x
        super().__init__(parent, bg=bg_outer, height=height, highlightthickness=0, bd=0)
        self._resize_and_draw()
        self.bind("<Configure>", lambda _e: self._draw())

    def set_text_and_colors(
        self,
        text: str | None = None,
        *,
        bg_outer: str | None = None,
        bg_fill: str | None = None,
        fg: str | None = None,
    ) -> None:
        if text is not None:
            self._text = text
        if bg_outer is not None:
            self.configure(bg=bg_outer)
        if bg_fill is not None:
            self._bg_fill = bg_fill
        if fg is not None:
            self._fg = fg
        self._resize_and_draw()

    def _resize_and_draw(self) -> None:
        tmp = self.create_text(0, 0, text=self._text, font=self._font)
        bbox = self.bbox(tmp)
        self.delete(tmp)
        tw = (bbox[2] - bbox[0]) if bbox else len(self._text) * 7
        self.configure(width=int(tw + self._pad_x * 2))
        self._draw()

    def _draw(self) -> None:
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        if w < 6 or h < 6:
            return
        draw_rounded_rect(self, 1, 1, w - 2, h - 2, h // 2, fill=self._bg_fill, outline="")
        self.create_text(w / 2.0, h / 2.0, text=self._text, fill=self._fg, font=self._font)


class RoundedProgressBar(tk.Canvas):
    """Thanh tiến trình bo tròn mượt cho thời gian sử dụng trong ngày."""

    def __init__(
        self,
        parent: tk.Widget,
        *,
        bg_outer: str,
        track_color: str,
        fill_color: str,
        height: int = 12,
    ) -> None:
        super().__init__(parent, bg=bg_outer, height=height, highlightthickness=0, bd=0)
        self._track = track_color
        self._fill = fill_color
        self._fraction = 0.0
        self.bind("<Configure>", lambda _e: self._draw())

    def set_value(
        self,
        fraction: float,
        *,
        fill_color: str | None = None,
        track_color: str | None = None,
        bg_outer: str | None = None,
    ) -> None:
        self._fraction = max(0.0, min(1.0, fraction))
        if fill_color is not None:
            self._fill = fill_color
        if track_color is not None:
            self._track = track_color
        if bg_outer is not None:
            self.configure(bg=bg_outer)
        self._draw()

    def _draw(self) -> None:
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        if w < 8 or h < 4:
            return
        r = h / 2.0
        draw_rounded_rect(self, 0, 0, w, h, r, fill=self._track, outline="")
        if self._fraction > 0.005:
            fw = max(h, w * self._fraction)
            draw_rounded_rect(self, 0, 0, min(w, fw), h, r, fill=self._fill, outline="")


class ScrollableFrame(tk.Frame):
    """Khung cuộn mượt hỗ trợ con lăn chuột cho các trang có nhiều thẻ."""

    def __init__(self, parent: tk.Widget, *, bg: str) -> None:
        super().__init__(parent, bg=bg)
        self.canvas = tk.Canvas(self, bg=bg, highlightthickness=0, bd=0)
        self.scrollbar = tk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.inner = tk.Frame(self.canvas, bg=bg)
        self._win_id = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.canvas.configure(yscrollcommand=self.scrollbar.set)

        self.canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.scrollbar.pack(side=tk.RIGHT, fill=tk.Y)

        self.inner.bind("<Configure>", lambda _e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(self._win_id, width=e.width))
        self.canvas.bind("<Enter>", lambda _e: self.canvas.bind_all("<MouseWheel>", self._on_mousewheel))
        self.canvas.bind("<Leave>", lambda _e: self.canvas.unbind_all("<MouseWheel>"))

    def _on_mousewheel(self, event: tk.Event) -> None:
        if self.inner.winfo_reqheight() > self.canvas.winfo_height():
            self.canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")
