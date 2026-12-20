"""平台分发（方案 A：并行实现 + 薄分发）。

Windows 分支逐字节等价现状（各 factory 走 WindowRuntimeFactory/
CaptureRuntimeFactory 默认参数）；Linux 分支把窗口/捕获运行时的可注入
factory 替换为 AT-SPI/X11 实现类。HomeArticleCursor 与
WechatBrowserTabService 两平台共用（决策记录 #5），不替换。

Linux 类顶层导入安全：gi/Atspi 只在 atspi_ops.py 独立脚本内延迟导入，
项目侧经 linux_atspi_bridge 子进程调用，venv 永不触碰 gi。
"""
from __future__ import annotations

import platform

from src.config.app_config import AppConfig
from src.modules.system.linux_system_proxy import LinuxSystemProxy
from src.modules.system.windows_system_proxy import WindowsSystemProxy
from src.modules.window.atspi_article_card_reader import AtspiArticleCardReader
from src.modules.window.atspi_article_clicker import AtspiArticleClicker
from src.modules.window.atspi_browser_tabs import AtspiWechatBrowserTabAdapter
from src.modules.window.atspi_home_reader import AtspiHomeReader
from src.modules.window.atspi_home_scroller import AtspiHomeScroller
from src.modules.window.atspi_window_test_reader import AtspiWindowTestReader
from src.modules.window.linux_home_window_finder import (
    find_wechat_home_window as linux_find_wechat_home_window,
)
from src.modules.window.linux_home_window_guard import LinuxHomeWindowGuard
from src.services.capture.capture_runtime_factory import CaptureRuntimeFactory
from src.services.capture.window_runtime_factory import WindowRuntimeFactory


def is_linux() -> bool:
    return platform.system() == "Linux"


def is_windows() -> bool:
    return platform.system() == "Windows"


def build_window_runtime_factory(config: AppConfig) -> WindowRuntimeFactory:
    """按平台装配窗口运行时工厂；Windows 分支保持全部默认参数。"""

    if is_linux():
        return WindowRuntimeFactory(
            config,
            reader_factory=AtspiArticleCardReader,
            scroller_factory=AtspiHomeScroller,
            window_test_reader_factory=AtspiWindowTestReader,
            home_finder=linux_find_wechat_home_window,
            home_reader_factory=AtspiHomeReader,
            guard_factory=LinuxHomeWindowGuard,
            clicker_factory=AtspiArticleClicker,
            tab_adapter_factory=AtspiWechatBrowserTabAdapter,
        )
    return WindowRuntimeFactory(config)


def build_capture_runtime_factory(
    config: AppConfig,
    window_factory: WindowRuntimeFactory,
) -> CaptureRuntimeFactory:
    """按平台装配捕获运行时工厂；Linux 换系统代理控制器（gsettings）。"""

    if is_linux():
        return CaptureRuntimeFactory(
            config,
            window_factory=window_factory,
            system_proxy_factory=LinuxSystemProxy,
        )
    return CaptureRuntimeFactory(config, window_factory=window_factory)