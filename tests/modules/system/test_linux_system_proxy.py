"""LinuxSystemProxy 快照往返保真测试：假 runner 记录全部 gsettings 调用。"""
from __future__ import annotations

import ast
from typing import Any, Sequence

from src.modules.system.linux_system_proxy import LinuxSystemProxy

# gsettings key → 测试键空间（空格转下划线）
_GKEY = {
    "mode": "mode",
    "autohost url": "autohost_url",
    "http host": "http_host",
    "http port": "http_port",
    "https host": "https_host",
    "https port": "https_port",
    "socks host": "socks_host",
    "socks port": "socks_port",
    "ignore-hosts": "ignore_hosts",
}


def _wire(value: Any) -> str:
    """gsettings 线形态：字符串单引号、数组方括号、其余原样。"""
    if value is None:
        return ""
    if isinstance(value, str):
        return f"'{value}'"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, list):
        return "[" + ", ".join(_wire(item) for item in value) + "]"
    return str(value)


def _unwire(text: str) -> Any:
    try:
        return ast.literal_eval(text)
    except (ValueError, SyntaxError):
        return text


class FakeRunner:
    """模拟 gsettings：get 返回预置值（线形态），set 记录解析后的值。"""

    def __init__(self, initial: dict[str, Any]) -> None:
        self._values: dict[str, Any] = dict(initial)
        self.calls: list[tuple[str, str, Any]] = []
        self._writes: dict[str, Any] = {}

    def __call__(self, argv: Sequence[str]) -> str:
        op, gkey = argv[1], argv[3]
        if gkey not in _GKEY:
            raise AssertionError(f"未预期的 gsettings key: {gkey}")
        key = _GKEY[gkey]
        if op == "get":
            self.calls.append(("get", key, None))
            return _wire(self._values.get(key))
        if op != "set":
            raise AssertionError(f"未预期的 gsettings 操作: {op}")
        value = _unwire(argv[4]) if len(argv) > 4 else None
        self.calls.append(("set", key, value))
        self._writes[key] = value
        self._values[key] = value
        return ""

    def writes_after_restore(self) -> dict[str, Any]:
        return dict(self._writes)


def test_restore_preserves_socks_and_pac() -> None:
    runner = FakeRunner(
        initial={
            "mode": "auto",
            "autohost_url": "http://example/proxy.pac",
            "socks_host": "127.0.0.1",
            "socks_port": 1080,
            "ignore_hosts": ["localhost", "127.0.0.0/8"],
        }
    )
    proxy = LinuxSystemProxy(runner=runner)
    snap = proxy.snapshot()
    proxy.enable("127.0.0.1:18000")
    proxy.restore(snap)
    writes = runner.writes_after_restore()
    assert writes["mode"] == "auto"
    assert writes["autohost_url"] == "http://example/proxy.pac"
    assert writes["socks_port"] == 1080