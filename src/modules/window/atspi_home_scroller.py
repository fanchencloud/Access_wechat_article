"""Linux 主页滚动器（Task 3 V2/V10 结论）。

V2：Atspi scroll 与 xdotool 滚轮对 WeChatAppEx 均无效，唯一有效手段是
键盘 Page_Down/Page_Up（实测约 610px/步≈一个视口）。像素换算仅作诊断
参考：wheel_steps 与按键步数 1:1 映射，由单次 scroll op 承载（窗口激活
只做一次，op 内部循环发键）。

V10：发键事件要求目标窗口持键盘焦点 → 滚动前 guard.activate
（xdotool windowactivate，精确 xid）；scroll op 内部的 windowactivate
（xdotool search --name）作为兜底。
"""
from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from typing import Any

from src.modules.window.linux_atspi_bridge import atspi_call
from src.modules.window.linux_home_window_guard import LinuxHomeWindowGuard


class AtspiHomeScroller:
    """方法面对齐 WechatHomeScroller（cursor 消费 scroll/wheel_steps）。

    工厂签名钉死：wheel_steps=、activation_wait_seconds=（见
    window_runtime_factory.py）；bridge/runner/sleep 为测试注入点。
    """

    def __init__(
        self,
        *,
        wheel_steps: int = 5,
        activation_wait_seconds: float = 0.05,
        bridge: Callable[..., Any] | None = None,
        runner: Callable[[Sequence[str]], str] | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._wheel_steps = max(1, int(wheel_steps))
        self._bridge: Callable[..., Any] = (
            bridge if bridge is not None else atspi_call
        )
        self._home_guard = LinuxHomeWindowGuard(
            activation_wait_seconds=activation_wait_seconds,
            runner=runner,
            sleep=sleep,
        )

    @property
    def wheel_steps(self) -> int:
        """返回普通向下滚动实际使用的默认步数（Linux 下即 Page_Down 次数）。"""

        return self._wheel_steps

    def scroll_down(
        self,
        home_window: Any,
        *,
        visible_targets: list | None = None,
    ) -> bool:
        return self.scroll(
            home_window,
            visible_targets=visible_targets or [],
            direction="down",
        )

    def scroll_up(
        self,
        home_window: Any,
        *,
        visible_targets: list | None = None,
    ) -> bool:
        return self.scroll(
            home_window,
            visible_targets=visible_targets or [],
            direction="up",
        )

    def scroll(
        self,
        home_window: Any,
        *,
        visible_targets: list | None = None,
        direction: str,
        wheel_steps: int | None = None,
    ) -> bool:
        # visible_targets 在 Linux 下不参与：键盘滚动无坐标语义（Windows
        # 版用于选滚动落点），签名保留以兼容 cursor 调用。
        normalized_direction = str(direction).strip().lower()
        if normalized_direction not in {"up", "down"}:
            raise ValueError(f"不支持的主页滚动方向：{direction}")

        frame_name = (
            getattr(home_window, "frame_name", "")
            or getattr(home_window, "title", "")
            or ""
        )
        if not frame_name:
            return False

        # V10：发键需键盘焦点，先以精确 xid 激活主页窗口。
        self._home_guard.activate(home_window)

        steps = (
            self._wheel_steps
            if wheel_steps is None
            else max(1, int(wheel_steps))
        )
        result = self._bridge(
            "scroll",
            {
                "frame": frame_name,
                "direction": normalized_direction,
                "steps": steps,
            },
        )
        return bool((result or {}).get("ok"))