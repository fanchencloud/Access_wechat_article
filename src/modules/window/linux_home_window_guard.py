"""Linux 主页窗口 guard。

V10 结论：AT-SPI 读取/press 不要求焦点；但 scroller 的发键事件
（Page_Down）要求键盘焦点，且 scroller 滚动前调用 guard.activate，
故 activate 执行 xdotool windowactivate。ensure_target_clickable 为
no-op：Linux 无坐标归属核对工具，且点击不要求焦点。
"""
from __future__ import annotations

import subprocess
import time
from collections.abc import Callable, Sequence
from typing import Any


class LinuxHomeWindowGuard:
    """零参可构造；runner/sleep 关键字注入（测试与装配用）。"""

    def __init__(
        self,
        *,
        activation_wait_seconds: float = 0.25,
        runner: Callable[[Sequence[str]], str] | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._activation_wait_seconds = max(0.0, float(activation_wait_seconds))
        self._runner: Callable[[Sequence[str]], str] = (
            runner if runner is not None else _subprocess_runner
        )
        self._sleep = sleep

    def activate(self, home_window: Any) -> None:
        xid = getattr(home_window, "xid", None)
        if not xid:
            return
        self._runner(["xdotool", "windowactivate", str(xid)])
        if self._activation_wait_seconds:
            self._sleep(self._activation_wait_seconds)

    def ensure_target_clickable(self, home_window: Any, target: Any) -> None:
        return


def _subprocess_runner(argv: Sequence[str]) -> str:
    subprocess.run(list(argv), capture_output=True, text=True, check=True)
    return ""