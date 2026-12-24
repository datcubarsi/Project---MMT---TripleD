"""Thiết lập danh sách điều khiển truy cập (ACL) an toàn trên Windows cho thư mục dữ liệu Agent (F5)."""
from __future__ import annotations

import logging
import os
import subprocess
from pathlib import Path

log = logging.getLogger("ogk_agent.acl")


def restrict_directory_acl(path: Path) -> bool:
    """Giới hạn quyền ghi thư mục chỉ cho `SYSTEM` và `Administrators` trên Windows (dùng SID chuẩn đa ngôn ngữ)."""
    path = Path(path)
    path.mkdir(parents=True, exist_ok=True)
    if os.name != "nt":
        return False

    try:
        proc = subprocess.run(
            [
                "icacls",
                str(path),
                "/inheritance:r",
                "/grant:r",
                "*S-1-5-18:(OI)(CI)F",     # NT AUTHORITY\SYSTEM
                "*S-1-5-32-544:(OI)(CI)F",  # BUILTIN\Administrators
            ],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        if proc.returncode == 0:
            log.info("Đã khóa ACL thư mục cấu hình chỉ cho SYSTEM và Administrators: %s", path)
            return True
        log.warning("Chưa áp dụng được ACL chặt cho %s (cần quyền Admin): %s", path, proc.stderr.strip() or proc.stdout.strip())
        return False
    except Exception as exc:
        log.warning("Lỗi khi thiết lập ACL cho %s: %s", path, exc)
        return False
