"""Linux 公众号主页窗口 finder：标题 + 进程 exe + 控件树物化三重确认。

超时语义对齐 Windows 版 wechat_home_window_finder：无候选返回 None；
轮询模式 deadline 过期 raise。timeout_seconds=None 为单次枚举（不轮询）。
"""
from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from src.modules.window.linux_atspi_bridge import atspi_call
from src.modules.window.linux_x11 import list_windows, window_process_exe

HOME_WINDOW_TITLES = frozenset({"公众号", "订阅号", "服务号"})
WECHAT_APPEXE_MARKER = "WeChatAppEx"
POLL_INTERVAL_SECONDS = 0.5

_LOGGER = logging.getLogger(__name__)


class LinuxHomeWindowFindTimeout(RuntimeError):
    """查找微信主页窗口超过配置时间。"""


@dataclass(frozen=True)
class LinuxHomeWindow:
    xid: str
    title: str
    pid: int
    rect: tuple[int, int, int, int]
    frame_name: str

    @property
    def handle(self) -> int:
        """共享消费方读 .handle；Linux 下 xid 即窗口标识。"""
        return int(self.xid, 16)


def rect_to_tuple(rect: Any) -> tuple[int, int, int, int]:
    """决策记录 #4：与 Windows 版重复定义（Linux 只处理元组/列表形态）。"""
    if isinstance(rect, (tuple, list)) and len(rect) == 4:
        return tuple(int(value) for value in rect)
    return (0, 0, 0, 0)


def find_wechat_home_window(
    *,
    timeout_seconds: float | None = None,
    monotonic: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> LinuxHomeWindow | None:
    deadline = (
        monotonic() + max(0.0, float(timeout_seconds))
        if timeout_seconds is not None
        else None
    )
    while True:
        match = _find_once()
        if match is not None:
            return match
        if deadline is None:
            _LOGGER.warning(
                "未找到微信公众号主页窗口：请先在微信中打开公众号主页窗口"
                "（无障碍开关置位后需重开窗口，控件树才会物化）。"
            )
            return None
        if monotonic() > deadline:
            raise LinuxHomeWindowFindTimeout("查找微信主页窗口超时")
        sleep(POLL_INTERVAL_SECONDS)


def _find_once() -> LinuxHomeWindow | None:
    for window in list_windows():
        title = window.title.strip()
        if title not in HOME_WINDOW_TITLES or window.pid is None:
            continue
        if WECHAT_APPEXE_MARKER not in window_process_exe(window.pid):
            continue
        # 控件树物化确认（spec C1）：frame 存在且 document web 可读。
        probe = atspi_call("exists", {"frame": title, "role": "document web"})
        if not (isinstance(probe, dict) and probe.get("found")):
            continue
        return LinuxHomeWindow(
            xid=window.xid,
            title=title,
            pid=window.pid,
            rect=rect_to_tuple((window.x, window.y, window.width, window.height)),
            frame_name=title,
        )
    return None