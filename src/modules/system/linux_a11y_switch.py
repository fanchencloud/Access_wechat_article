"""GNOME 无障碍开关（screen-reader-enabled）检查与置位。

WeChatAppEx 控件树物化依赖该开关（spec C1）；开关置 true 后 systemd 会拉起
Orca 朗读屏幕，但 V4 已验证 Orca 可 mask/stop 抑制且不影响控件树物化
（spec §6 V4）——告知文案由 Task 17 生成，本模块只管开关。
"""
from __future__ import annotations

import subprocess
from collections.abc import Callable, Sequence

from src.modules.system.linux_system_proxy import CommandRunner

_SCHEMA = "org.gnome.desktop.a11y.applications"
_KEY = "screen-reader-enabled"


class LinuxA11ySwitch:
    """零参可构造，runner= 关键字注入（测试与装配用）。"""

    def __init__(self, runner: CommandRunner | None = None) -> None:
        self._runner: CommandRunner = runner if runner is not None else _subprocess_runner

    def is_screen_reader_enabled(self) -> bool:
        out = self._runner(["gsettings", "get", _SCHEMA, _KEY]).strip().strip("'\"")
        return out.lower() == "true"

    def set_screen_reader_enabled(self, enabled: bool) -> None:
        self._runner(["gsettings", "set", _SCHEMA, _KEY, "true" if enabled else "false"])

    def ensure_enabled(self) -> bool:
        """确保开关为 true；返回 True 表示本次由 false 置为 true（调用方据此告知用户）。"""
        if self.is_screen_reader_enabled():
            return False
        self.set_screen_reader_enabled(True)
        return True


def _subprocess_runner(argv: Sequence[str]) -> str:
    proc = subprocess.run(list(argv), capture_output=True, text=True, check=True)
    return proc.stdout