"""Linux GNOME/gsettings 系统代理控制器：快照保真、无损恢复。

WeChatAppEx 遵守 gsettings 系统代理（spec C5）。快照把全部相关字段存进
`ProxySnapshot.raw`，restore 只认 raw，避免覆盖用户其它代理设置。
"""
from __future__ import annotations

import ast
import subprocess
from collections.abc import Callable, Sequence
from typing import Any

from src.modules.proxy.proxy_state import ProxySnapshot

CommandRunner = Callable[[Sequence[str]], str]


def _parse_wire(text: str) -> Any:
    """gsettings get 输出形态：'str' / 123 / ['a', 'b'] / 空。"""
    text = str(text or "").strip()
    if not text:
        return None
    try:
        return ast.literal_eval(text)
    except (ValueError, SyntaxError):
        return text


def _to_wire(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return f"'{value}'"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, list):
        return "[" + ", ".join(_to_wire(item) for item in value) + "]"
    return str(value)


class LinuxSystemProxy:
    """通过 gsettings 读写 GNOME 系统代理。

    runner 注入约定：零参可构造（默认 subprocess 执行 gsettings），
    Task 12 分发装配与测试用 runner= 关键字注入假实现。
    """

    SCHEMA = "org.gnome.system.proxy"

    def __init__(self, runner: CommandRunner | None = None) -> None:
        self._runner: CommandRunner = runner if runner is not None else _subprocess_runner

    def snapshot(self) -> ProxySnapshot:
        return self._read_snapshot()

    def current(self) -> ProxySnapshot:
        return self._read_snapshot()

    def enable(self, server: str) -> None:
        """server 形如 "127.0.0.1:18000" → mode=manual + http/https host/port。"""
        host, _, port = str(server).strip().rpartition(":")
        if not host or not port:
            raise ValueError(f"代理地址格式应为 host:port，收到 {server!r}")
        self._set("mode", "manual")
        for prefix in ("http", "https"):
            schema = self._endpoint_schema(prefix)
            self._set("host", host, schema=schema)
            self._set("port", int(port), schema=schema)

    def restore(self, snapshot: ProxySnapshot) -> None:
        """只认 snapshot.raw；缺失则防御性 raise（Windows 快照不可用于 Linux）。"""
        raw = snapshot.raw
        if raw is None:
            raise ValueError("ProxySnapshot.raw 缺失，无法无损恢复 Linux 系统代理")
        self._set("mode", raw["mode"])
        self._set("autoconfig-url", raw["pac_url"])
        for prefix in ("http", "https", "socks"):
            schema = self._endpoint_schema(prefix)
            self._set("host", raw[prefix]["host"], schema=schema)
            self._set("port", raw[prefix]["port"], schema=schema)
        self._set("ignore-hosts", raw["ignore_hosts"])

    def _read_snapshot(self) -> ProxySnapshot:
        raw = self._read_raw()
        http, https = raw["http"], raw["https"]
        return ProxySnapshot(
            enabled=(raw["mode"] == "manual"),
            server=f"http={http['host']}:{http['port']};https={https['host']}:{https['port']}",
            bypass=";".join(raw["ignore_hosts"]),
            auto_config_url=raw["pac_url"] if raw["mode"] == "auto" else "",
            raw=raw,
        )

    def _read_raw(self) -> dict[str, Any]:
        return {
            "mode": str(self._get("mode") or ""),
            "pac_url": str(self._get("autoconfig-url") or ""),
            "http": self._read_endpoint("http"),
            "https": self._read_endpoint("https"),
            "socks": self._read_endpoint("socks"),
            "ignore_hosts": [str(item) for item in (self._get("ignore-hosts") or [])],
        }

    def _endpoint_schema(self, prefix: str) -> str:
        """http/https/socks 端点键在各自子 schema（org.gnome.system.proxy.http 等）。"""
        return f"{self.SCHEMA}.{prefix}"

    def _read_endpoint(self, prefix: str) -> dict[str, Any]:
        schema = self._endpoint_schema(prefix)
        host = self._get("host", schema=schema)
        port = self._get("port", schema=schema)
        return {
            "host": str(host or ""),
            "port": int(port) if port else 0,
        }

    def _get(self, key: str, *, schema: str | None = None) -> Any:
        return _parse_wire(
            self._runner(["gsettings", "get", schema or self.SCHEMA, key])
        )

    def _set(self, key: str, value: Any, *, schema: str | None = None) -> None:
        self._runner(
            ["gsettings", "set", schema or self.SCHEMA, key, _to_wire(value)]
        )


def _subprocess_runner(argv: Sequence[str]) -> str:
    proc = subprocess.run(list(argv), capture_output=True, text=True, check=True)
    return proc.stdout