"""Giám sát tiến trình Windows và chặn/mở ứng dụng theo `app_mode` (`blocklist` / `allowlist`).

Tính năng:
- Quét tiến trình đang chạy qua `psutil`, đối chiếu theo tên ứng dụng VÀ mã băm SHA-256 của tệp thực thi
  (có đệm kết quả băm theo `(path, mtime_ns, size)` để tránh tốn CPU, đồng thời nhận diện ngay cả khi trẻ đổi tên `.exe`).
- Luôn bảo vệ danh sách tiến trình cốt lõi của Windows và chính tiến trình OGK Agent để không bao giờ gây treo máy.
- Ghi nhận chính xác vòng đời `app_start` và `app_stop` (kèm `duration_sec`) phục vụ báo cáo `top_apps` bên server.
- Kết thúc tiến trình vi phạm và ghi nhận `blocked_app`.
"""
from __future__ import annotations

import hashlib
import logging
import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import psutil

log = logging.getLogger("ogk_agent.app_control")

# Các tiến trình hệ thống cốt lõi của Windows & bản thân agent không bao giờ bị chặn ở chế độ allowlist
PROTECTED_SYSTEM_APPS: frozenset[str] = frozenset(
    {
        "system",
        "system idle process",
        "registry",
        "smss.exe",
        "csrss.exe",
        "wininit.exe",
        "services.exe",
        "lsass.exe",
        "svchost.exe",
        "fontdrvhost.exe",
        "winlogon.exe",
        "dwm.exe",
        "explorer.exe",
        "sihost.exe",
        "taskhostw.exe",
        "ctfmon.exe",
        "conhost.exe",
        "runtimebroker.exe",
        "searchindexer.exe",
        "securityhealthservice.exe",
        "msmpeng.exe",
        "audiodg.exe",
        "spoolsv.exe",
        "dllhost.exe",
        "wmiprvse.exe",
        "lsaiso.exe",
        "memory compression",
        "python.exe",
        "pythonw.exe",
        "ogk_agent.exe",
    }
)


def _norm_app_name(name: str) -> str:
    n = (name or "").strip().lower()
    return n[:-4] if n.endswith(".exe") else n


@dataclass(frozen=True)
class AppRuleItem:
    name: str
    norm_name: str
    sha256: str | None


@dataclass
class _TrackedProcess:
    pid: int
    name: str
    started_at: float


class AppController:
    """Theo dõi, ghi nhận thời lượng và chặn tiến trình vi phạm chính sách ứng dụng."""

    def __init__(
        self,
        *,
        scan_interval_sec: float = 2.5,
        enforce_kill: bool = True,
        on_event: Callable[[str, str, int], None] | None = None,
        on_blocked: Callable[[str, str], None] | None = None,
    ) -> None:
        self.scan_interval_sec = max(0.5, float(scan_interval_sec))
        self.enforce_kill = enforce_kill
        self._on_event = on_event
        self._on_blocked = on_blocked

        self._lock = threading.RLock()
        self._paused: bool = False
        self._mode: str = "blocklist"
        self._rules: list[AppRuleItem] = []
        self._rule_names: set[str] = set()
        self._rule_hashes: set[str] = set()

        # Cache SHA-256: path -> (mtime_ns, size, sha256_hex)
        self._hash_cache: dict[str, tuple[int, int, str]] = {}
        # Theo dõi các tiến trình người dùng đang chạy: pid -> _TrackedProcess
        self._tracked: dict[int, _TrackedProcess] = {}
        self._own_pid = os.getpid()

        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def set_paused(self, paused: bool) -> None:
        with self._lock:
            self._paused = bool(paused)

    def update_policy(self, policy_data: dict[str, Any]) -> None:
        mode = str(policy_data.get("app_mode", "blocklist")).strip().lower()
        if mode not in ("blocklist", "allowlist"):
            mode = "blocklist"

        parsed: list[AppRuleItem] = []
        names: set[str] = set()
        hashes: set[str] = set()
        for item in policy_data.get("apps") or []:
            if not isinstance(item, dict):
                continue
            raw_name = str(item.get("name", "")).strip()
            if not raw_name:
                continue
            norm = _norm_app_name(raw_name)
            sha = item.get("sha256")
            sha_clean = str(sha).strip().lower() if sha else None
            parsed.append(AppRuleItem(name=raw_name, norm_name=norm, sha256=sha_clean))
            names.add(norm)
            if sha_clean:
                hashes.add(sha_clean)

        with self._lock:
            self._mode = mode
            self._rules = parsed
            self._rule_names = names
            self._rule_hashes = hashes

    def compute_file_sha256(self, exe_path: str | None) -> str | None:
        """Tính SHA-256 tệp thực thi có cache theo mtime và kích thước tệp."""
        if not exe_path:
            return None
        try:
            st = os.stat(exe_path)
        except OSError:
            return None

        with self._lock:
            cached = self._hash_cache.get(exe_path)
            if cached and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
                return cached[2]

        try:
            h = hashlib.sha256()
            with Path(exe_path).open("rb") as f:
                while True:
                    chunk = f.read(65536)
                    if not chunk:
                        break
                    h.update(chunk)
            digest = h.hexdigest().lower()
        except OSError:
            return None

        with self._lock:
            if len(self._hash_cache) > 2000:
                self._hash_cache.clear()
            self._hash_cache[exe_path] = (st.st_mtime_ns, st.st_size, digest)
        return digest

    def is_protected(self, pid: int, name: str, exe_path: str | None) -> bool:
        if pid in (0, 4, self._own_pid):
            return True
        low_name = (name or "").strip().lower()
        if low_name in PROTECTED_SYSTEM_APPS:
            return True
        if exe_path:
            low_path = exe_path.replace("/", "\\").lower()
            if "\\windows\\system32\\" in low_path or "\\windows\\syswow64\\" in low_path:
                return True
        return False

    def is_blocked(self, name: str, exe_path: str | None) -> tuple[bool, str]:
        """Kiểm tra ứng dụng có bị chặn hay không; trả về `(blocked, reason)`."""
        norm = _norm_app_name(name)
        with self._lock:
            if self._paused:
                return False, "parent_paused"
            mode = self._mode
            rule_names = set(self._rule_names)
            rule_hashes = set(self._rule_hashes)

        matched_name = norm in rule_names
        matched_hash = False
        if not matched_name and rule_hashes and exe_path:
            digest = self.compute_file_sha256(exe_path)
            matched_hash = bool(digest and digest in rule_hashes)

        matched = matched_name or matched_hash
        if mode == "blocklist":
            if matched_hash:
                return True, "blocked_app_sha256"
            if matched_name:
                return True, "blocked_app_name"
            return False, "allowed"

        # Chế độ allowlist: chỉ cho phép ứng dụng khớp danh sách
        if matched:
            return False, "allowlist_match"
        return True, "not_in_allowlist"

    def scan_once(self) -> list[str]:
        """Quét một lượt các tiến trình đang chạy; trả về danh sách tên ứng dụng vừa bị chặn."""
        now = time.monotonic()
        seen_pids: set[int] = set()
        blocked_now: list[str] = []

        for proc in psutil.process_iter(["pid", "name", "exe"]):
            try:
                pid = int(proc.info["pid"])
                name = (proc.info.get("name") or "").strip()
                exe = proc.info.get("exe")
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                continue

            if not name or self.is_protected(pid, name, exe):
                continue

            blocked, reason = self.is_blocked(name, exe)
            if blocked:
                killed = self._terminate_process(proc) if self.enforce_kill else True
                if killed:
                    blocked_now.append(name)
                    self._emit_event("blocked_app", name, 0)
                    if self._on_blocked:
                        try:
                            self._on_blocked(name, reason)
                        except Exception as exc:
                            log.debug("Lỗi callback on_blocked: %s", exc)
                continue

            seen_pids.add(pid)
            if pid not in self._tracked:
                self._tracked[pid] = _TrackedProcess(pid=pid, name=name, started_at=now)
                self._emit_event("app_start", name, 0)

        # Kiểm tra các tiến trình đã tắt -> ghi nhận app_stop kèm duration_sec
        exited = [pid for pid in list(self._tracked.keys()) if pid not in seen_pids]
        for pid in exited:
            rec = self._tracked.pop(pid)
            duration = max(1, int(now - rec.started_at))
            self._emit_event("app_stop", rec.name, duration)

        return blocked_now

    def flush_running_apps(self) -> None:
        """Ghi nhận `app_stop` cho các ứng dụng đang theo dõi khi tắt Agent để không mất thời lượng báo cáo."""
        now = time.monotonic()
        for pid in list(self._tracked.keys()):
            rec = self._tracked.pop(pid)
            duration = max(1, int(now - rec.started_at))
            self._emit_event("app_stop", rec.name, duration)

    @staticmethod
    def _terminate_process(proc: psutil.Process) -> bool:
        try:
            proc.terminate()
            try:
                proc.wait(timeout=1.5)
            except psutil.TimeoutExpired:
                proc.kill()
            log.info("Đã chặn tiến trình vi phạm: %s (pid=%d)", proc.name(), proc.pid)
            return True
        except (psutil.NoSuchProcess, psutil.AccessDenied) as exc:
            log.debug("Không thể kết thúc tiến trình pid=%s: %s", getattr(proc, "pid", "?"), exc)
            return False

    def _emit_event(self, event_type: str, subject: str, duration_sec: int) -> None:
        if self._on_event:
            try:
                self._on_event(event_type, subject, duration_sec)
            except Exception as exc:
                log.debug("Lỗi gửi sự kiện app_control %s: %s", event_type, exc)

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="ogk-app-control", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5.0)
        self.flush_running_apps()

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.scan_once()
            except Exception as exc:
                log.debug("Lỗi trong chu kỳ quét ứng dụng: %s", exc)
            self._stop.wait(timeout=self.scan_interval_sec)
