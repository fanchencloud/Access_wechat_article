"""linux finder + guard：标题/进程/控件树确认匹配、超时语义、xdotool 激活。"""
from __future__ import annotations

import logging

import pytest

from src.modules.window import linux_home_window_finder as finder_mod
from src.modules.window.linux_home_window_finder import (
    LinuxHomeWindow,
    LinuxHomeWindowFindTimeout,
    find_wechat_home_window,
)
from src.modules.window.linux_home_window_guard import LinuxHomeWindowGuard
from src.modules.window.linux_x11 import X11Window


def _stub_process_and_atspi(
    monkeypatch,
    *,
    exe: str = "/opt/wechat/RadiumWMPF/runtime/WeChatAppEx",
    found: bool = True,
) -> None:
    monkeypatch.setattr(finder_mod, "window_process_exe", lambda pid: exe)
    monkeypatch.setattr(
        finder_mod, "atspi_call", lambda op, args=None, timeout=15.0: {"found": found}
    )


def test_finder_matches_home_title_and_wechat_process(monkeypatch) -> None:
    monkeypatch.setattr(
        finder_mod,
        "list_windows",
        lambda: [
            X11Window("0x1", "微信", 111, 984, 650),
            X11Window("0x2", "公众号", 222, 600, 800),
        ],
    )
    _stub_process_and_atspi(monkeypatch)
    window = find_wechat_home_window(timeout_seconds=1)
    assert window is not None
    assert window.title == "公众号"
    assert window.xid == "0x2"
    assert window.handle == 0x2


def test_finder_returns_none_and_logs_guidance_when_no_candidate(
    monkeypatch, caplog
) -> None:
    monkeypatch.setattr(
        finder_mod, "list_windows", lambda: [X11Window("0x1", "微信", 111, 984, 650)]
    )
    _stub_process_and_atspi(monkeypatch)
    with caplog.at_level(logging.WARNING, logger=finder_mod.__name__):
        window = find_wechat_home_window(timeout_seconds=None)
    assert window is None
    assert "公众号主页" in caplog.text


def test_finder_raises_on_poll_timeout(monkeypatch) -> None:
    monkeypatch.setattr(finder_mod, "list_windows", lambda: [])
    _stub_process_and_atspi(monkeypatch)
    with pytest.raises(LinuxHomeWindowFindTimeout):
        find_wechat_home_window(timeout_seconds=0.01)


def test_finder_rejects_unmaterialized_tree(monkeypatch) -> None:
    monkeypatch.setattr(
        finder_mod, "list_windows", lambda: [X11Window("0x2", "公众号", 222, 600, 800)]
    )
    _stub_process_and_atspi(monkeypatch, found=False)
    assert find_wechat_home_window(timeout_seconds=None) is None


def test_guard_activates_via_xdotool() -> None:
    calls: list[list[str]] = []

    def runner(argv) -> str:
        calls.append(list(argv))
        return ""

    guard = LinuxHomeWindowGuard(activation_wait_seconds=0.0, runner=runner)
    window = LinuxHomeWindow(
        xid="0x2", title="公众号", pid=222, rect=(0, 0, 600, 800), frame_name="公众号"
    )
    guard.activate(window)
    assert calls[0][:3] == ["xdotool", "windowactivate", "0x2"]


def test_guard_ensure_target_clickable_is_noop() -> None:
    guard = LinuxHomeWindowGuard(activation_wait_seconds=0.0)
    guard.ensure_target_clickable(object(), object())