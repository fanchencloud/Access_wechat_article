"""HomeScanService.initialize 的 G2 自动打开钩子测试（Linux + Windows）。

钩子行为（spec G2 / Task 13 直播结论 / Windows 搜一搜直播验证）：
- Linux 且 command.target_account 非空时，经 AtspiSearchAutomator 自动
  搜索并打开公众号主页，然后重跑 find_home_window。
- Windows 且 command.target_account 非空时，经 WindowsSearchAutomator
  自动打开；搜一搜流程为原页内导航（无独立主页弹窗），直接返回自动化
  定位到的窗口，不重跑 find_home_window。
- 非目标平台或未填账号时保持原文案 raise。
- 自动打开失败时给出含「登录」的指引文案；Windows 文案不引用 Ctrl+F
  （Windows 上无效）。
- Windows 搜一搜结果页窗口可能被 finder 当作主页候选（标题同为「微信」）：
  读到「… - 搜一搜」标题时，有标识改走自动打开，无标识给出明确指引。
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


def make_service(
    window_factory, automator_factory=None, *, account_names: list[str] | None = None
) -> HomeScanService:
    service = HomeScanService(
        window_factory=window_factory,
        config=None,
        search_automator_factory=automator_factory,
    )
    # 跳过主页身份读取链（create_home_reader/UIA），只验证定位钩子。
    # account_names 按调用序弹出（耗尽后保持最后一项），模拟陈旧搜一搜
    # 结果页被 finder 选中后自动打开恢复的场景。
    names = list(account_names) if account_names is not None else ["测试公众号"]

    def read_home_info(window):
        name = names.pop(0) if len(names) > 1 else names[0]
        return SimpleNamespace(account_name=name)

    service._read_home_info_after_activation = read_home_info  # type: ignore[method-assign]
    return service


def counting_automator_factory(opened: list, result=None):
    def factory():
        opened.append("called")
        return FakeAutomator(result)

    return factory


def patch_platform(monkeypatch, *, linux: bool, windows: bool) -> None:
    monkeypatch.setattr(home_scan_mod, "is_linux", lambda: linux)
    monkeypatch.setattr(home_scan_mod, "is_windows", lambda: windows)


def test_windows_auto_open_success(monkeypatch):
    """Windows 且填写账号：经 WindowsSearchAutomator 打开，直接返回其窗口。"""
    patch_platform(monkeypatch, linux=False, windows=True)
    fake_window = SimpleNamespace(handle="67890")
    window_factory = FakeWindowFactory([None])
    automator = FakeAutomator(fake_window)
    service = make_service(window_factory, lambda: automator)
    command = MainFlowCommand(target_count=1, target_account="lhktzb")

    session = service.initialize(command)

    assert automator.opened == ["lhktzb"]
    # 原页内导航无独立主页弹窗：不重跑 find_home_window（平票可能选错窗口）。
    assert window_factory.find_calls == 1
    assert session.window is fake_window
    assert session.account_name == "测试公众号"


def test_windows_auto_open_failure_guidance(monkeypatch):
    """Windows 自动打开失败：指引含「登录」，且不引用 Linux 的 Ctrl+F。"""
    patch_platform(monkeypatch, linux=False, windows=True)
    window_factory = FakeWindowFactory([None])
    automator = FakeAutomator(None)
    service = make_service(window_factory, lambda: automator)
    command = MainFlowCommand(target_count=1, target_account="lhktzb")

    with pytest.raises(HomeScanError) as exc_info:
        service.initialize(command)

    message = str(exc_info.value)
    assert "登录" in message
    assert "Ctrl+F" not in message
    assert automator.opened == ["lhktzb"]


def test_windows_without_target_account_unchanged(monkeypatch):
    """Windows 未填账号：保持原文案 raise，自动化不触发。"""
    patch_platform(monkeypatch, linux=False, windows=True)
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


def test_non_platform_ignores_target_account(monkeypatch):
    """非 Linux 非 Windows：钩子不触发，保持原文案 raise。"""
    patch_platform(monkeypatch, linux=False, windows=False)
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


def test_windows_stale_search_results_routes_to_auto_open(monkeypatch):
    """finder 选中陈旧搜一搜结果页（标题「… - 搜一搜」）且填了账号：
    改走自动打开（自动化复用/重导航该窗口），用恢复后的名称建会话。"""
    patch_platform(monkeypatch, linux=False, windows=True)
    stale_window = SimpleNamespace(handle="11111")
    recovered_window = SimpleNamespace(handle="22222")
    window_factory = FakeWindowFactory([stale_window])
    automator = FakeAutomator(recovered_window)
    service = make_service(
        window_factory,
        lambda: automator,
        account_names=["lhktzb - 搜一搜", "测试公众号"],
    )
    command = MainFlowCommand(target_count=1, target_account="lhktzb")

    session = service.initialize(command)

    assert automator.opened == ["lhktzb"]
    # 结果页窗口不需要重找：find 只调用了一次（返回陈旧窗口）。
    assert window_factory.find_calls == 1
    assert session.window is recovered_window
    assert session.account_name == "测试公众号"


def test_windows_stale_search_results_without_target_guides(monkeypatch):
    """陈旧搜一搜结果页且未填账号：给出明确指引，不静默扫描结果页。"""
    patch_platform(monkeypatch, linux=False, windows=True)
    stale_window = SimpleNamespace(handle="11111")
    opened: list[str] = []
    service = make_service(
        FakeWindowFactory([stale_window]),
        counting_automator_factory(opened),
        account_names=["lhktzb - 搜一搜"],
    )
    command = MainFlowCommand(target_count=1)

    with pytest.raises(HomeScanError) as exc_info:
        service.initialize(command)

    message = str(exc_info.value)
    assert "搜一搜搜索结果页" in message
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


def test_windows_batch_identifiers_skip_finder(monkeypatch):
    """Windows 批量标识（协调器标记 batch_position）：跳过 finder 直接走
    搜一搜自动化——上一账号的主页窗口标题同为「微信」，finder 平票会误选。"""
    patch_platform(monkeypatch, linux=False, windows=True)
    fake_window = SimpleNamespace(handle="33333")
    window_factory = FakeWindowFactory([fake_window])  # finder 有窗口也不得被调用。
    automator = FakeAutomator(fake_window)
    service = make_service(window_factory, lambda: automator)
    command = MainFlowCommand(
        target_count=1, target_account="hhttzb", batch_position=2
    )

    session = service.initialize(command)

    assert window_factory.find_calls == 0
    assert automator.opened == ["hhttzb"]
    assert session.window is fake_window


def test_windows_single_identifier_still_uses_finder(monkeypatch):
    """单标识（batch_position=0）保持原行为：finder 优先，命中即不用自动化。"""
    patch_platform(monkeypatch, linux=False, windows=True)
    fake_window = SimpleNamespace(handle="44444")
    window_factory = FakeWindowFactory([fake_window])
    opened: list[str] = []
    service = make_service(window_factory, counting_automator_factory(opened))
    command = MainFlowCommand(target_count=1, target_account="lhktzb")

    session = service.initialize(command)

    assert window_factory.find_calls == 1
    assert session.window is fake_window
    assert opened == []


def test_windows_find_timeout_not_swallowed(monkeypatch):
    """Windows 侧 find 抛出的异常原样传播，钩子不接管。"""
    patch_platform(monkeypatch, linux=False, windows=True)
    opened: list[str] = []
    window_factory = FakeWindowFactory([LinuxHomeWindowFindTimeout("查找超时")])
    service = make_service(window_factory, counting_automator_factory(opened))
    command = MainFlowCommand(target_count=1, target_account="lhktzb")

    with pytest.raises(LinuxHomeWindowFindTimeout):
        service.initialize(command)
    assert opened == []