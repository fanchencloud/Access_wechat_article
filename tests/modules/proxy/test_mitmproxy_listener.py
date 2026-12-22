from __future__ import annotations

import asyncio
import sys
import threading
import time
import types

import pytest

from src.modules.proxy.capture_buffer import CaptureBuffer
from src.modules.proxy.mitmproxy_listener import (
    MitmproxyListener,
    MitmproxyListenerError,
)


class _FakeAddons:
    def __init__(self) -> None:
        self.added: list[object] = []

    def add(self, addon: object) -> None:
        self.added.append(addon)


class _FakeDumpMaster:
    """假 DumpMaster：run_mode/init_delay/init_error 控制初始化与运行行为。"""

    run_mode = "hang"  # "hang"=等待 shutdown；"complete"=立即结束
    init_delay = 0.0
    init_error: Exception | None = None
    instances: list["_FakeDumpMaster"] = []

    def __init__(self, opts: object, **kwargs: object) -> None:
        if _FakeDumpMaster.init_delay > 0:
            time.sleep(_FakeDumpMaster.init_delay)
        if _FakeDumpMaster.init_error is not None:
            raise _FakeDumpMaster.init_error
        self.opts = opts
        self.addons = _FakeAddons()
        self.run_started = threading.Event()
        self.shutdown_calls = 0
        self.finished = False
        self._shutdown = asyncio.Event()
        _FakeDumpMaster.instances.append(self)

    async def run(self) -> None:
        self.run_started.set()
        if _FakeDumpMaster.run_mode == "complete":
            self.finished = True
            return
        await self._shutdown.wait()
        self.finished = True

    def shutdown(self) -> None:
        self.shutdown_calls += 1
        self._shutdown.set()


@pytest.fixture(autouse=True)
def _reset_fake_dump_master():
    _FakeDumpMaster.run_mode = "hang"
    _FakeDumpMaster.init_delay = 0.0
    _FakeDumpMaster.init_error = None
    _FakeDumpMaster.instances.clear()
    yield
    _FakeDumpMaster.run_mode = "hang"
    _FakeDumpMaster.init_delay = 0.0
    _FakeDumpMaster.init_error = None
    _FakeDumpMaster.instances.clear()


def _install_fake_mitmproxy(monkeypatch: pytest.MonkeyPatch) -> None:
    options_module = types.ModuleType("mitmproxy.options")

    class Options:
        def __init__(self, **kwargs: object) -> None:
            self.kwargs = kwargs

    options_module.Options = Options
    dump_module = types.ModuleType("mitmproxy.tools.dump")
    dump_module.DumpMaster = _FakeDumpMaster
    tools_module = types.ModuleType("mitmproxy.tools")
    tools_module.dump = dump_module
    mitmproxy_module = types.ModuleType("mitmproxy")
    mitmproxy_module.options = options_module
    mitmproxy_module.tools = tools_module
    monkeypatch.setitem(sys.modules, "mitmproxy", mitmproxy_module)
    monkeypatch.setitem(sys.modules, "mitmproxy.options", options_module)
    monkeypatch.setitem(sys.modules, "mitmproxy.tools", tools_module)
    monkeypatch.setitem(sys.modules, "mitmproxy.tools.dump", dump_module)


def _make_listener(
    tmp_path,
    *,
    connect_checker,
    ready_timeout_seconds: float,
    shutdown_timeout_seconds: float = 0.1,
) -> MitmproxyListener:
    return MitmproxyListener(
        host="127.0.0.1",
        port=18999,
        confdir=tmp_path / "confdir",
        ssl_insecure=True,
        buffer=CaptureBuffer(task_id="t", attempt_id="a"),
        ready_timeout_seconds=ready_timeout_seconds,
        shutdown_timeout_seconds=shutdown_timeout_seconds,
        connect_checker=connect_checker,
    )


def test_stop_during_slow_init_exits_before_binding_port(tmp_path, monkeypatch):
    # 回归（2026-12-22 实证）：冷启动导入超过 READY 超时 → stop() 无法送达
    # shutdown（_loop/_master 未就绪）→ 旧实现留下线程在初始化完成后照常
    # run() 绑定端口，僵尸线程永久占用端口，后续 MITM 启动全部报"端口已被占用"。
    _FakeDumpMaster.init_delay = 0.8
    _install_fake_mitmproxy(monkeypatch)
    listener = _make_listener(
        tmp_path,
        connect_checker=lambda host, port: False,
        ready_timeout_seconds=0.2,
        shutdown_timeout_seconds=0.05,
    )
    with pytest.raises(MitmproxyListenerError) as excinfo:
        listener.start()
    message = str(excinfo.value)
    # 原始失败原因（READY 超时）不再被清理异常掩盖；清理失败降级为后缀。
    assert "等待 MITM 监听端口超时" in message
    assert "未在截止时间" in message

    thread = listener._thread
    assert thread is not None
    thread.join(timeout=3.0)
    assert not thread.is_alive()
    # 初始化已完成但停止标志已登记：run() 从未被调用，端口从未被绑定。
    assert len(_FakeDumpMaster.instances) == 1
    assert not _FakeDumpMaster.instances[0].run_started.is_set()


def test_stop_while_running_delivers_shutdown_and_thread_exits(tmp_path, monkeypatch):
    _FakeDumpMaster.run_mode = "hang"
    _install_fake_mitmproxy(monkeypatch)

    def _checker(host: str, port: int) -> bool:
        # 模拟真实端口语义：start() 预检时必须空闲，run() 开始后才"可连接"。
        instances = _FakeDumpMaster.instances
        return bool(instances) and instances[0].run_started.is_set()

    listener = _make_listener(
        tmp_path,
        connect_checker=_checker,
        ready_timeout_seconds=2.0,
        shutdown_timeout_seconds=2.0,
    )
    started_at = listener.start()
    assert started_at > 0
    assert len(_FakeDumpMaster.instances) == 1
    master = _FakeDumpMaster.instances[0]
    assert master.run_started.wait(timeout=2.0)
    listener.stop()
    assert master.shutdown_calls == 1
    assert master.finished


def test_start_reports_thread_error_without_masking(tmp_path, monkeypatch):
    _FakeDumpMaster.init_error = ValueError("boom")
    _install_fake_mitmproxy(monkeypatch)
    listener = _make_listener(
        tmp_path,
        connect_checker=lambda host, port: False,
        ready_timeout_seconds=1.0,
        shutdown_timeout_seconds=0.5,
    )
    with pytest.raises(MitmproxyListenerError) as excinfo:
        listener.start()
    message = str(excinfo.value)
    # 原始线程异常必须出现在消息里，清理阶段不得掩盖它。
    assert "boom" in message
    assert "监听启动失败" in message or "监听端口超时" in message