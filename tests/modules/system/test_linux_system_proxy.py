"""LinuxSystemProxy 快照往返保真测试：假 runner 记录全部 gsettings 调用。

FakeRunner 按**真实 GNOME schema** 校验（2026-12-20 `gsettings list-keys`
实测）：主 schema `org.gnome.system.proxy` 只有 mode/autoconfig-url/
ignore-hosts/use-same-proxy 四键；http/https/socks 端点在各自子 schema
（`org.gnome.system.proxy.http` 等，键为 host/port）。写了不存在的
schema/key 立即 AssertionError——防止「假 runner 跟着生产代码键名写」
的缺口再犯（E2E 直播曾实测发现 'autohost url'/'http host' 等键不存在）。
"""
from __future__ import annotations

import ast
from typing import Any, Sequence

from src.modules.system.linux_system_proxy import LinuxSystemProxy

MAIN = "org.gnome.system.proxy"

# 真实 schema 键集（gsettings list-keys 实测 2026-12-20）
_REAL_KEYS: dict[str, set[str]] = {
    MAIN: {"mode", "autoconfig-url", "ignore-hosts", "use-same-proxy"},
    f"{MAIN}.http": {
        "host",
        "port",
        "enabled",
        "use-authentication",
        "authentication-user",
        "authentication-password",
    },
    f"{MAIN}.https": {"host", "port"},
    f"{MAIN}.socks": {"host", "port"},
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
    """模拟 gsettings：按真实 schema 校验键；get 返回预置值，set 记录。"""

    def __init__(self, initial: dict[tuple[str, str], Any]) -> None:
        self._values: dict[tuple[str, str], Any] = dict(initial)
        self.calls: list[tuple[str, str, str, Any]] = []
        self._writes: dict[tuple[str, str], Any] = {}

    def __call__(self, argv: Sequence[str]) -> str:
        op, schema, key = argv[1], argv[2], argv[3]
        if schema not in _REAL_KEYS:
            raise AssertionError(f"不存在的 gsettings schema: {schema}")
        if key not in _REAL_KEYS[schema]:
            raise AssertionError(f"不存在的 gsettings key: {schema} {key}")
        if op == "get":
            self.calls.append(("get", schema, key, None))
            return _wire(self._values.get((schema, key)))
        if op != "set":
            raise AssertionError(f"未预期的 gsettings 操作: {op}")
        value = _unwire(argv[4]) if len(argv) > 4 else None
        self.calls.append(("set", schema, key, value))
        self._writes[(schema, key)] = value
        self._values[(schema, key)] = value
        return ""

    def writes(self) -> dict[tuple[str, str], Any]:
        return dict(self._writes)


def make_user_state() -> dict[tuple[str, str], Any]:
    """用户真实状态（2026-12-20 实测：clash 7897 + PAC url 并存）。"""
    return {
        (MAIN, "mode"): "manual",
        (MAIN, "autoconfig-url"): "http://127.0.0.1:39689/commands/pac",
        (MAIN, "ignore-hosts"): ["localhost"],
        (f"{MAIN}.http", "host"): "127.0.0.1",
        (f"{MAIN}.http", "port"): 7897,
        (f"{MAIN}.https", "host"): "127.0.0.1",
        (f"{MAIN}.https", "port"): 7897,
        (f"{MAIN}.socks", "host"): "127.0.0.1",
        (f"{MAIN}.socks", "port"): 7897,
    }


def test_snapshot_reads_real_schema_keys() -> None:
    runner = FakeRunner(initial=make_user_state())
    proxy = LinuxSystemProxy(runner=runner)
    snap = proxy.snapshot()
    assert snap.enabled is True
    assert "127.0.0.1:7897" in snap.server
    assert snap.raw["pac_url"] == "http://127.0.0.1:39689/commands/pac"
    assert snap.raw["socks"]["port"] == 7897


def test_enable_writes_main_mode_and_sub_schemas() -> None:
    runner = FakeRunner(initial=make_user_state())
    proxy = LinuxSystemProxy(runner=runner)
    proxy.enable("127.0.0.1:18000")
    writes = runner.writes()
    assert writes[(MAIN, "mode")] == "manual"
    assert writes[(f"{MAIN}.http", "host")] == "127.0.0.1"
    assert writes[(f"{MAIN}.http", "port")] == 18000
    assert writes[(f"{MAIN}.https", "host")] == "127.0.0.1"
    assert writes[(f"{MAIN}.https", "port")] == 18000


def test_restore_preserves_socks_and_pac() -> None:
    runner = FakeRunner(initial=make_user_state())
    proxy = LinuxSystemProxy(runner=runner)
    snap = proxy.snapshot()
    proxy.enable("127.0.0.1:18000")
    proxy.restore(snap)
    writes = runner.writes()
    assert writes[(MAIN, "mode")] == "manual"
    assert writes[(MAIN, "autoconfig-url")] == "http://127.0.0.1:39689/commands/pac"
    assert writes[(f"{MAIN}.http", "port")] == 7897
    assert writes[(f"{MAIN}.socks", "port")] == 7897