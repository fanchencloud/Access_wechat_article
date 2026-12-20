"""HomeScanService.initialize 的 Linux G2 自动打开钩子测试。

钩子行为（spec G2 / Task 13 直播结论）：
- 仅 Linux 且 command.target_account 非空时，经 AtspiSearchAutomator 自动
  搜索并打开公众号主页，然后重跑 find_home_window。
- 非 Linux（G3）或未填账号时保持原文案 raise。
- 自动打开失败时给出含「登录」「搜一搜」的指引文案（V8：无需重启微信）。
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

import src.services.main_flow.home_scan_service as home_scan_mod
from src.services.main_flow.home_scan_service import HomeScanError, HomeScanService
from src.services.main_flow.main_flow_models import MainFlowCommand
from src.modules.window.linux_home_window_finder import LinuxHomeWindowFindTimeout


class FakeWindowFactory:
    """按序列返回 find_home_window 结果；序列耗尽后返回 None。

    序列元素为异常实例时 raise 它——真实 Linux finder 轮询超时不返回
    None 而是 raise LinuxHomeWindowFindTimeout（E2E 直播实证）。
    """

    def __init__(self, windows: list) -> None:
        self._windows = list(windows)
        self.find_calls = 0

    def create_reader(self):
        return object()

    def find_home_window(self, *, reader, timeout_seconds):
        self.find_calls += 1
        if not self._windows:
            return None
        item = self._windows.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item

    def create_cursor(self, *, reader, account_name, trace):
        return object()

    def create_scroller(self):
        return object()


class FakeAutomator:
    def __init__(self, result) -> None:
        self._result = result
        self.opened: list[str] = []

    def open_official_account(self, account_identifier: str):
        self.opened.append(account_identifier)
        return self._result


def make_service(window_factory, automator_factory=None) -> HomeScanService:
    service = HomeScanService(
        window_factory=window_factory,
        config=None,
        search_automator_factory=automator_factory,
    )
    # 跳过主页身份读取链（create_home_reader/UIA），只验证定位钩子。
    service._read_home_info_after_activation = (  # type: ignore[method-assign]
        lambda window: SimpleNamespace(account_name="测试公众号")
    )
    return service


def counting_automator_factory(opened: list, result=None):
    def factory():
        opened.append("called")
        return FakeAutomator(result)

    return factory


def test_windows_ignores_target_account(monkeypatch):
    monkeypatch.setattr(home_scan_mod, "is_linux", lambda: False)
    opened: list[str] = []
    service = make_service(
        FakeWindowFactory([None]),
        counting_automator_factory(opened),
    )
    command = MainFlowCommand(target_count=1, target_account="lhktzb")
    with pytest.raises(HomeScanError) as exc_info:
        service.initialize(command)
    assert "未找到公众号主页窗口" in str(exc_info.value)
    assert opened == []


def test_linux_without_target_account_unchanged(monkeypatch):
    monkeypatch.setattr(home_scan_mod, "is_linux", lambda: True)
    opened: list[str] = []
    service = make_service(
        FakeWindowFactory([None]),
        counting_automator_factory(opened),
    )
    command = MainFlowCommand(target_count=1)
    with pytest.raises(HomeScanError) as exc_info:
        service.initialize(command)
    assert "未找到公众号主页窗口" in str(exc_info.value)
    assert opened == []


def test_linux_auto_open_success(monkeypatch):
    monkeypatch.setattr(home_scan_mod, "is_linux", lambda: True)
    fake_window = SimpleNamespace(handle="12345")
    window_factory = FakeWindowFactory([None, fake_window])
    automator = FakeAutomator(object())
    service = make_service(window_factory, lambda: automator)
    command = MainFlowCommand(target_count=1, target_account="lhktzb")

    session = service.initialize(command)

    assert automator.opened == ["lhktzb"]
    assert window_factory.find_calls == 2
    assert session.window is fake_window
    assert session.account_name == "测试公众号"


def test_linux_auto_open_failure_guidance(monkeypatch):
    monkeypatch.setattr(home_scan_mod, "is_linux", lambda: True)
    window_factory = FakeWindowFactory([None])
    automator = FakeAutomator(None)
    service = make_service(window_factory, lambda: automator)
    command = MainFlowCommand(target_count=1, target_account="lhktzb")

    with pytest.raises(HomeScanError) as exc_info:
        service.initialize(command)

    message = str(exc_info.value)
    assert "登录" in message
    assert "搜一搜" in message
    assert automator.opened == ["lhktzb"]


def test_linux_auto_open_takes_over_find_timeout(monkeypatch):
    """真实 Linux finder 轮询超时 raise 而非返回 None——钩子必须接管。

    E2E 直播实证：旧钩子只处理 None，find raise 时自动打开永远不触发。
    """
    monkeypatch.setattr(home_scan_mod, "is_linux", lambda: True)
    fake_window = SimpleNamespace(handle="12345")
    window_factory = FakeWindowFactory(
        [LinuxHomeWindowFindTimeout("查找微信主页窗口超时"), fake_window]
    )
    automator = FakeAutomator(object())
    service = make_service(window_factory, lambda: automator)
    command = MainFlowCommand(target_count=1, target_account="lhktzb")

    session = service.initialize(command)

    assert automator.opened == ["lhktzb"]
    assert window_factory.find_calls == 2
    assert session.window is fake_window


def test_windows_find_timeout_not_swallowed(monkeypatch):
    """Windows 侧 find 抛出的异常原样传播，钩子不接管。"""
    monkeypatch.setattr(home_scan_mod, "is_linux", lambda: False)
    opened: list[str] = []
    window_factory = FakeWindowFactory([LinuxHomeWindowFindTimeout("查找超时")])
    service = make_service(window_factory, counting_automator_factory(opened))
    command = MainFlowCommand(target_count=1, target_account="lhktzb")

    with pytest.raises(LinuxHomeWindowFindTimeout):
        service.initialize(command)
    assert opened == []