"""Linux 搜一搜自动化（Task 13 V1/V3/G2 点击结论）。

Task 13 直播验证钉死实现路径（brief 草图按 V1/V3 未定时写 insert-text/press，
已被推翻）：
- V1：搜一搜 entry 的 Atspi 文本接口（insert_text/set_text_contents）静默无效
  （is_editable_text=False）→ 文本输入走 xdotool 键盘合成：先用 AT-SPI 实时
  rect 坐标点击 entry 获焦（windowactivate 单独不转移焦点到 entry），再
  ctrl+a + type + Return（实测中英文混合 type 有效、Return 执行搜索）。
- G2 点击：搜一搜窗口所有 button 的 Atspi actions 为空、do_action press 无效
  → 账号结果走 xdotool 坐标点击（AT-SPI 取实时 rect → mousemove+click）。
- V3：Ctrl+F 能唤起/置顶/关闭态重开搜一搜 → 搜一搜缺席时向主窗口（非
  WeChatAppEx 的 "微信" 窗口）发 Ctrl+F。
- V8：老进程新开的 WeChatAppEx 窗口均物化，无需重启微信。

搜一搜窗口定位：X11 标题 "微信" + 进程 exe 含 WeChatAppEx（主窗口标题同为
"微信" 但 exe 不含，二者可分）。账号结果按钮以 name 含 "账号描述" 为特征
（区别于文章结果按钮）。
"""
from __future__ import annotations

import logging
import subprocess
import time
from collections.abc import Callable, Sequence
from typing import Any

from src.modules.window.atspi_article_card_reader import iter_dict_nodes
from src.modules.window.linux_atspi_bridge import atspi_call
from src.modules.window.linux_home_window_finder import (
    WECHAT_APPEXE_MARKER,
    LinuxHomeWindow,
    LinuxHomeWindowFindTimeout,
    find_wechat_home_window,
)
from src.modules.window.linux_x11 import list_windows, window_process_exe

_LOGGER = logging.getLogger(__name__)

# 窗口/节点识别常量。
SEARCH_WINDOW_TITLE = "微信"  # 搜一搜窗口与主窗口 X11 标题同为 "微信"。
SEARCH_FRAME_NAME = "微信"  # 搜一搜窗口 AT-SPI frame 名（dump-tree 用）。
ACCOUNT_RESULT_MARKER = "账号描述"  # 账号结果按钮 name 特征（区别于文章结果）。
ENTRY_MIN_WIDTH = 100  # 搜索框 entry 宽度下限（排除隐藏/小 entry）。
DUMP_MAX_DEPTH = 20  # 搜一搜树较浅，20 足够（V9 主页日期深度 13–14）。

# xdotool 合成/轮询常量。
POLL_INTERVAL_SECONDS = 0.5
ACTIVATE_WAIT_SECONDS = 0.3
TYPE_DELAY_MS = 60  # xdotool type 每键延迟，防输入过快丢字。


def _center(rect: Sequence[int]) -> tuple[int, int]:
    """rect (x, y, w, h) → 中心点 (cx, cy)。"""
    x, y, width, height = rect
    return (int(x) + int(width) // 2, int(y) + int(height) // 2)


class AtspiSearchAutomator:
    """搜一搜自动化：唤起 → 输入账号标识 → 搜索 → 点账号结果 → 等主页窗口。

    工厂签名钉死：search_window_timeout_seconds=、bridge=（见
    window_runtime_factory.py）；runner/window_lister/exe_prober/finder/sleep/
    monotonic 为测试注入点（对齐 Task 9 scroller 模式）。
    """

    def __init__(
        self,
        *,
        search_window_timeout_seconds: float = 5.0,
        bridge: Callable[..., Any] | None = None,
        runner: Callable[[Sequence[str]], str] | None = None,
        window_lister: Callable[[], list] | None = None,
        exe_prober: Callable[[int], str] | None = None,
        finder: Callable[..., LinuxHomeWindow | None] | None = None,
        sleep: Callable[[float], None] = time.sleep,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._timeout_seconds = max(0.0, float(search_window_timeout_seconds))
        self._bridge: Callable[..., Any] = bridge if bridge is not None else atspi_call
        self._runner: Callable[[Sequence[str]], str] = (
            runner if runner is not None else _subprocess_runner
        )
        self._window_lister = (
            window_lister if window_lister is not None else list_windows
        )
        self._exe_prober = exe_prober if exe_prober is not None else window_process_exe
        self._finder = finder if finder is not None else find_wechat_home_window
        self._sleep = sleep
        self._monotonic = monotonic

    def open_official_account(
        self, account_identifier: str
    ) -> LinuxHomeWindow | None:
        """打开指定公众号的主页窗口；失败返回 None（指引写入日志）。"""
        identifier = str(account_identifier or "").strip()
        if not identifier:
            _LOGGER.warning("账号标识为空，无法打开公众号主页。")
            return None

        search_window = self._ensure_search_window()
        if search_window is None:
            _LOGGER.warning(
                "未能自动打开搜一搜窗口：请手动打开搜一搜（微信左上角搜索），"
                "再重试。"
            )
            return None

        if not self._type_and_search(search_window, identifier):
            _LOGGER.warning("搜一搜输入账号标识失败（未找到搜索框 entry）。")
            return None

        account_rect = self._poll_account_button_rect(self._timeout_seconds)
        if account_rect is None:
            _LOGGER.warning(
                f"搜一搜未匹配到账号结果：{identifier}（无此公众号或结果尚未加载）。"
            )
            return None

        # G2 点击：坐标点击账号结果按钮（Atspi press 对此窗口无效）。
        self._click_at(_center(account_rect))

        home_window = self._wait_home_window(self._timeout_seconds)
        if home_window is None:
            _LOGGER.warning("点击账号结果后公众号主页窗口未出现。")
            return None
        return home_window

    # ---- 搜一搜窗口定位与唤起 ----

    def _ensure_search_window(self):
        search_window = self._find_search_window()
        if search_window is not None:
            return search_window
        # V3：搜一搜缺席时向主窗口发 Ctrl+F 唤起，再轮询其出现。
        self._invoke_search_window()
        return self._poll_search_window(self._timeout_seconds)

    def _iter_named_windows(self):
        for window in self._window_lister():
            title = (getattr(window, "title", "") or "").strip()
            if title != SEARCH_WINDOW_TITLE:
                continue
            if getattr(window, "pid", None) is None:
                continue
            yield window

    def _find_search_window(self):
        # 搜一搜 = 标题 "微信" + WeChatAppEx 进程（内嵌浏览器渲染进程）。
        for window in self._iter_named_windows():
            if WECHAT_APPEXE_MARKER in self._exe_prober(window.pid):
                return window
        return None

    def _find_main_window(self):
        # 主窗口 = 标题 "微信" + 非 WeChatAppEx 进程（Qt 定制构建，C3）。
        for window in self._iter_named_windows():
            if WECHAT_APPEXE_MARKER not in self._exe_prober(window.pid):
                return window
        return None

    def _invoke_search_window(self) -> bool:
        main_window = self._find_main_window()
        if main_window is None:
            _LOGGER.warning("未找到微信主窗口，无法发 Ctrl+F 唤起搜一搜。")
            return False
        self._activate(main_window.xid)
        self._key("ctrl+f")
        return True

    def _poll_search_window(self, timeout: float):
        deadline = self._monotonic() + max(0.0, timeout)
        while True:
            window = self._find_search_window()
            if window is not None:
                return window
            if self._monotonic() > deadline:
                return None
            self._sleep(POLL_INTERVAL_SECONDS)

    # ---- 输入与搜索（V1：坐标点击获焦 + 键盘合成）----

    def _type_and_search(self, search_window: Any, identifier: str) -> bool:
        self._activate(search_window.xid)
        entry_rect = self._find_entry_rect()
        if entry_rect is None:
            return False
        # V1：坐标点击 entry 获键盘焦点（windowactivate 单独不转移焦点）。
        self._click_at(_center(entry_rect))
        self._sleep(ACTIVATE_WAIT_SECONDS)
        self._key("ctrl+a")  # 全选，替换输入框原有内容。
        self._runner(
            [
                "xdotool",
                "type",
                "--clearmodifiers",
                "--delay",
                str(TYPE_DELAY_MS),
                identifier,
            ]
        )
        self._sleep(ACTIVATE_WAIT_SECONDS)
        self._key("Return")  # V1：Return 执行搜索。
        return True

    def _find_entry_rect(self):
        tree = self._bridge(
            "dump-tree", {"frame": SEARCH_FRAME_NAME, "max_depth": DUMP_MAX_DEPTH}
        )
        for node in iter_dict_nodes(tree or {}):
            if (node.get("role") or "") != "entry":
                continue
            rect = node.get("rect") or []
            if len(rect) == 4 and int(rect[2]) >= ENTRY_MIN_WIDTH:
                return tuple(int(value) for value in rect)
        return None

    # ---- 账号结果（G2 点击：坐标点击）----

    def _poll_account_button_rect(self, timeout: float):
        deadline = self._monotonic() + max(0.0, timeout)
        while True:
            rect = self._find_account_button_rect_once()
            if rect is not None:
                return rect
            if self._monotonic() > deadline:
                return None
            self._sleep(POLL_INTERVAL_SECONDS)

    def _find_account_button_rect_once(self):
        tree = self._bridge(
            "dump-tree", {"frame": SEARCH_FRAME_NAME, "max_depth": DUMP_MAX_DEPTH}
        )
        for node in iter_dict_nodes(tree or {}):
            if (node.get("role") or "") != "button":
                continue
            if ACCOUNT_RESULT_MARKER not in (node.get("name") or ""):
                continue
            rect = node.get("rect") or []
            if len(rect) == 4:
                return tuple(int(value) for value in rect)
        return None

    # ---- 主页窗口 ----

    def _wait_home_window(self, timeout: float):
        try:
            return self._finder(timeout_seconds=timeout)
        except LinuxHomeWindowFindTimeout:
            return None

    # ---- xdotool 原语 ----

    def _activate(self, xid: Any) -> None:
        self._runner(["xdotool", "windowactivate", str(xid)])
        if ACTIVATE_WAIT_SECONDS:
            self._sleep(ACTIVATE_WAIT_SECONDS)

    def _key(self, key: str) -> None:
        self._runner(["xdotool", "key", key])

    def _click_at(self, point: tuple[int, int]) -> None:
        x, y = point
        self._runner(["xdotool", "mousemove", str(x), str(y)])
        self._runner(["xdotool", "click", "1"])


def _subprocess_runner(argv: Sequence[str]) -> str:
    subprocess.run(list(argv), capture_output=True, text=True, check=True)
    return ""