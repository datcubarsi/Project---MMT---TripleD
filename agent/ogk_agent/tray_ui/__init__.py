"""Phần giao diện biểu tượng góc màn hình và cửa sổ xem thông tin của trẻ."""

from .transparency import (
    _KID_THEME,
    build_transparency_text,
    format_block_explanation,
    format_duration_vi,
    make_mascot_image,
)
from ogk_agent.tray_ui.tray import (
    TrayApp,
    TrayGuiHandle,
    ensure_tray_not_hidden,
    main,
    make_tray_icon_image,
    resolve_ipc_token,
)

__all__ = [
    "_KID_THEME",
    "TrayApp",
    "TrayGuiHandle",
    "build_transparency_text",
    "ensure_tray_not_hidden",
    "format_block_explanation",
    "format_duration_vi",
    "main",
    "make_mascot_image",
    "make_tray_icon_image",
    "resolve_ipc_token",
]
