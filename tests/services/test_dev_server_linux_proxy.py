"""dev_server._system_proxy_controller 平台分发测试。

E2E 直播验证发现的适配缺口：dev_server 硬编码 WindowsSystemProxy，
Linux 下健康检测（https）/代理状态/手动代理开关全部抛
「系统代理控制仅支持 Windows」。修复：按 is_linux() 分发。
"""
from __future__ import annotations

from pathlib import Path

import dev_server
from src.modules.system.linux_system_proxy import LinuxSystemProxy
from src.modules.system.windows_system_proxy import WindowsSystemProxy


def make_backend() -> dev_server.DevBackendContext:
    return dev_server.DevBackendContext(
        project_root=Path("/tmp/awa-test"),
        runtime=None,
        db_path=Path("/tmp/awa-test/awa.sqlite3"),
        task_manager=None,
    )


def test_linux_controller_is_linux_proxy(monkeypatch) -> None:
    monkeypatch.setattr(dev_server, "is_linux", lambda: True)
    backend = make_backend()
    controller = dev_server._system_proxy_controller(backend)
    assert isinstance(controller, LinuxSystemProxy)
    assert backend.system_proxy is controller


def test_windows_controller_unchanged(monkeypatch) -> None:
    monkeypatch.setattr(dev_server, "is_linux", lambda: False)
    backend = make_backend()
    controller = dev_server._system_proxy_controller(backend)
    assert isinstance(controller, WindowsSystemProxy)