"""Task 12：平台分发（方案 A 薄分发——Windows 装配现状逐字节等价，
Linux 分支接 AT-SPI 实现类；HomeArticleCursor/WechatBrowserTabService
两平台共用，决策记录 #5，Linux 分支不替换这两个 factory）。"""
from __future__ import annotations

import platform
from types import SimpleNamespace

from src.modules.system.linux_system_proxy import LinuxSystemProxy
from src.modules.system.windows_system_proxy import WindowsSystemProxy
from src.modules.window.atspi_article_card_reader import AtspiArticleCardReader
from src.modules.window.atspi_article_clicker import AtspiArticleClicker
from src.modules.window.atspi_browser_tabs import AtspiWechatBrowserTabAdapter
from src.modules.window.atspi_home_reader import AtspiHomeReader
from src.modules.window.atspi_home_scroller import AtspiHomeScroller
from src.modules.window.atspi_window_test_reader import AtspiWindowTestReader
from src.modules.window.home_article_cursor import HomeArticleCursor
from src.modules.window.home_window_activation import WindowsHomeWindowGuard
from src.modules.window.linux_home_window_finder import (
    find_wechat_home_window as linux_find_home_window,
)
from src.modules.window.linux_home_window_guard import LinuxHomeWindowGuard
from src.modules.window.wechat_browser_tabs import WechatBrowserTabService
from src.modules.window.wechat_home_window_finder import (
    find_wechat_home_window as windows_find_home_window,
)
from src.services.capture import platform_runtime
from src.services.capture.capture_runtime_factory import CaptureRuntimeFactory
from src.services.capture.window_runtime_factory import WindowRuntimeFactory


CONFIG_STUB = SimpleNamespace(window=SimpleNamespace())


def test_is_linux_follows_platform_system(monkeypatch):
    monkeypatch.setattr(platform, "system", lambda: "Linux")
    assert platform_runtime.is_linux() is True

    monkeypatch.setattr(platform, "system", lambda: "Windows")
    assert platform_runtime.is_linux() is False


def test_windows_branch_returns_current_defaults(monkeypatch):
    monkeypatch.setattr(platform_runtime, "is_linux", lambda: False)

    factory = platform_runtime.build_window_runtime_factory(CONFIG_STUB)

    assert type(factory) is WindowRuntimeFactory
    assert factory._home_finder is windows_find_home_window
    assert factory._guard_factory is WindowsHomeWindowGuard

    capture = platform_runtime.build_capture_runtime_factory(CONFIG_STUB, factory)

    assert type(capture) is CaptureRuntimeFactory
    assert capture._system_proxy_factory is WindowsSystemProxy


def test_linux_branch_wires_linux_classes(monkeypatch):
    monkeypatch.setattr(platform_runtime, "is_linux", lambda: True)

    factory = platform_runtime.build_window_runtime_factory(CONFIG_STUB)

    assert type(factory) is WindowRuntimeFactory
    assert factory._home_finder is linux_find_home_window
    assert factory._reader_factory is AtspiArticleCardReader
    assert factory._scroller_factory is AtspiHomeScroller
    assert factory._window_test_reader_factory is AtspiWindowTestReader
    assert factory._home_reader_factory is AtspiHomeReader
    assert factory._guard_factory is LinuxHomeWindowGuard
    assert factory._clicker_factory is AtspiArticleClicker
    assert factory._tab_adapter_factory is AtspiWechatBrowserTabAdapter

    capture = platform_runtime.build_capture_runtime_factory(CONFIG_STUB, factory)

    assert capture._system_proxy_factory is LinuxSystemProxy


def test_linux_branch_keeps_shared_cursor_and_tab_service(monkeypatch):
    # 决策记录 #5：游标与标签服务两平台共用，Linux 分支不替换。
    monkeypatch.setattr(platform_runtime, "is_linux", lambda: True)

    factory = platform_runtime.build_window_runtime_factory(CONFIG_STUB)

    assert factory._cursor_factory is HomeArticleCursor
    assert factory._tab_service_factory is WechatBrowserTabService