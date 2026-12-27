"""Unit tests cho kiểm soát tiến trình theo tên, SHA-256 chống đổi tên và bảo vệ tiến trình hệ thống (F2)."""
from __future__ import annotations

import hashlib
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from ogk_agent.enforcer import app_control as ac_mod
from ogk_agent.enforcer.app_control import AppController

pytestmark = pytest.mark.unit


def test_app_control_detects_renamed_executable_via_sha256(tmp_path: Path):
    """Tiêu chí nghiệm thu F2: đổi tên notepad.exe -> game.exe vẫn bị nhận diện qua mã băm SHA-256."""
    orig = tmp_path / "notepad.exe"
    orig.write_bytes(b"MZ-simulated-notepad-executable-binary-content")
    sha = hashlib.sha256(orig.read_bytes()).hexdigest()

    renamed = tmp_path / "game.exe"
    shutil.copyfile(orig, renamed)

    ctrl = AppController()
    ctrl.update_policy({
        "app_mode": "blocklist",
        "apps": [{"name": "notepad.exe", "sha256": sha}],
    })

    blocked, reason = ctrl.is_blocked("game.exe", str(renamed))
    assert blocked is True
    assert reason == "blocked_app_sha256"


def test_app_control_allowlist_protects_system_processes(tmp_path: Path):
    """Chế độ allowlist chặn ứng dụng lạ nhưng tuyệt đối không chặn tiến trình Windows/Agent cốt lõi."""
    ctrl = AppController()
    ctrl.update_policy({
        "app_mode": "allowlist",
        "apps": [{"name": "olm_app.exe", "sha256": None}],
    })

    assert ctrl.is_protected(4, "System", None) is True
    assert ctrl.is_protected(1000, "explorer.exe", r"C:\Windows\explorer.exe") is True
    assert ctrl.is_protected(1001, "helper.exe", r"C:\Windows\System32\helper.exe") is True

    blocked_olm, _ = ctrl.is_blocked("olm_app.exe", str(tmp_path / "olm_app.exe"))
    blocked_other, reason = ctrl.is_blocked("random_game.exe", str(tmp_path / "random_game.exe"))
    assert blocked_olm is False
    assert blocked_other is True and reason == "not_in_allowlist"


def test_app_control_scan_once_lifecycle_and_kill(monkeypatch, tmp_path: Path):
    """scan_once phát hiện app_start, app_stop (kèm duration_sec) và kết thúc tiến trình bị chặn (F2, F3)."""
    events: list[tuple[str, str, int]] = []
    blocked_cb: list[tuple[str, str]] = []
    terminated: list[int] = []

    class FakeProc:
        def __init__(self, pid: int, name: str, exe: str):
            self.pid = pid
            self._name = name
            self.info = {"pid": pid, "name": name, "exe": exe}

        def name(self) -> str:
            return self._name

        def terminate(self) -> None:
            terminated.append(self.pid)

        def wait(self, timeout: float = 1.5) -> None:
            return None

        def kill(self) -> None:
            terminated.append(self.pid)

    bad_exe = tmp_path / "badgame.exe"
    bad_exe.write_bytes(b"bad-binary")
    good_exe = tmp_path / "code.exe"
    good_exe.write_bytes(b"good-binary")

    ctrl = AppController(
        enforce_kill=True,
        on_event=lambda t, s, d: events.append((t, s, d)),
        on_blocked=lambda n, r: blocked_cb.append((n, r)),
    )
    ctrl.update_policy({
        "app_mode": "blocklist",
        "apps": [{"name": "badgame.exe", "sha256": None}],
    })

    # Lượt 1: có 1 app bị chặn và 1 app hợp lệ đang chạy
    round_procs = [
        FakeProc(5001, "badgame.exe", str(bad_exe)),
        FakeProc(5002, "code.exe", str(good_exe)),
    ]
    monkeypatch.setattr(ac_mod.psutil, "process_iter", lambda _attrs: round_procs)
    killed = ctrl.scan_once()
    assert killed == ["badgame.exe"]
    assert 5001 in terminated
    assert ("blocked_app", "badgame.exe", 0) in events
    assert ("app_start", "code.exe", 0) in events
    assert ("badgame.exe", "blocked_app_name") in blocked_cb

    # Lượt 2: app hợp lệ đã tắt -> sinh app_stop với duration >= 1
    monkeypatch.setattr(ac_mod.psutil, "process_iter", lambda _attrs: [])
    ctrl.scan_once()
    stops = [e for e in events if e[0] == "app_stop" and e[1] == "code.exe"]
    assert len(stops) == 1
    assert stops[0][2] >= 1


def test_app_control_parent_pause_temporarily_unblocks(tmp_path: Path, monkeypatch):
    """Khi phụ huynh bật Tạm nghỉ 2h (F4), AppController không chặn ứng dụng cho tới khi tắt tạm nghỉ."""
    killed_pids: list[int] = []

    class FakeProc:
        def __init__(self, pid: int, name: str, exe: str) -> None:
            self.pid = pid
            self._name = name
            self.info = {"pid": pid, "name": name, "exe": exe}

        def name(self) -> str:
            return self._name

        def terminate(self) -> None:
            killed_pids.append(self.pid)

        def wait(self, timeout: float = 1.5) -> None:
            return None

        def kill(self) -> None:
            killed_pids.append(self.pid)

    game_exe = tmp_path / "badgame.exe"
    game_exe.write_bytes(b"game")
    ctrl = AppController(enforce_kill=True)
    ctrl.update_policy({"app_mode": "blocklist", "apps": [{"name": "badgame.exe", "sha256": None}]})
    monkeypatch.setattr(ac_mod.psutil, "process_iter", lambda _attrs: [FakeProc(7001, "badgame.exe", str(game_exe))])

    ctrl.set_paused(True)
    assert ctrl.is_blocked("badgame.exe", str(game_exe)) == (False, "parent_paused")
    assert ctrl.scan_once() == [] and killed_pids == []

    ctrl.set_paused(False)
    assert ctrl.is_blocked("badgame.exe", str(game_exe)) == (True, "blocked_app_name")
    assert ctrl.scan_once() == ["badgame.exe"] and 7001 in killed_pids


def test_app_blocked_shows_explanation_dialog_and_friendly_reason(monkeypatch, make_agent_config):
    """Nghiệm thu F2: khi chặn ứng dụng phải giải thích lý do rõ ràng và bật cửa sổ thông báo, không im lặng."""
    from ogk_agent import service as svc_mod
    from ogk_agent.service import AgentRuntime
    from ogk_agent.tray_ui.block_dialog import explain_block_reason

    title_sha, detail_sha = explain_block_reason("blocked_app_sha256")
    assert "danh sách chặn" in title_sha and "đổi tên" in detail_sha

    title_budget, detail_budget = explain_block_reason("budget_exceeded:games")
    assert "Trò chơi" in title_budget and "hết thời gian" in detail_budget

    dialog_calls: list[tuple[str, str, str]] = []

    def fake_launch(app_name: str, reason: str, *, ipc_url: str = "", cooldown_sec: float = 5.0) -> bool:
        dialog_calls.append((app_name, reason, ipc_url))
        return True

    monkeypatch.setattr(svc_mod, "launch_block_dialog_async", fake_launch)

    cfg = make_agent_config(show_block_dialog=True)
    rt = AgentRuntime(cfg)
    try:
        rt._on_app_blocked("game.exe", "blocked_app_sha256")
        assert len(dialog_calls) == 1
        assert dialog_calls[0][0] == "game.exe"
        assert dialog_calls[0][1] == "blocked_app_sha256"

        notifs = rt.drain_notifications()
        assert len(notifs) == 1
        assert notifs[0]["kind"] == "app_blocked"
        assert notifs[0]["dialog_shown"] is True
        assert "danh sách chặn" in notifs[0]["body"]
    finally:
        rt.stop()
