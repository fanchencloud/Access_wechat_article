"""账号采集结束后的主页窗口关闭与前台"切回主页"辅助函数测试。

覆盖三层接线：
- HomeScanService.close_home：只关闭自动打开（auto_opened）的主页窗口；
- 前台流程模块级辅助 _capture_home_tab / _ensure_home_tab_active：
  替身服务缺方法或抛异常时静默降级，不影响采集主链路；
- 主流程协调器的 close_home 钩子见 test_main_flow_coordinator_batch.py。
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from src.services.capture.platform_runtime import is_windows
from src.services.main_flow import home_scan_service as home_scan_module
from src.services.main_flow.home_scan_service import HomeScanService, HomeScanSession
from src.services.task.initial_content_storage_huey_service import (
    _capture_home_tab,
    _ensure_home_tab_active,
)

_WINDOWS_ONLY = pytest.mark.skipif(not is_windows(), reason="主页窗口关闭仅 Windows 生效")


def make_session(*, auto_opened: bool, handle: int = 300) -> HomeScanSession:
    return HomeScanSession(
        window=SimpleNamespace(handle=handle),
        account_name="测试公众号",
        cursor=None,
        scroller=SimpleNamespace(),
        date_filter=None,
        command=None,
        auto_opened=auto_opened,
    )


def make_service(monkeypatch, calls: list) -> HomeScanService:
    def _close(handle: int) -> str:
        calls.append(handle)
        return "WM_CLOSE"

    monkeypatch.setattr(home_scan_module, "close_wechat_window", _close)
    return HomeScanService(window_factory=None, config=None)


@_WINDOWS_ONLY
def test_close_home_closes_auto_opened_window(monkeypatch):
    calls: list[int] = []
    make_service(monkeypatch, calls).close_home(make_session(auto_opened=True))

    assert calls == [300]


@_WINDOWS_ONLY
def test_close_home_keeps_manual_window(monkeypatch):
    calls: list[int] = []
    make_service(monkeypatch, calls).close_home(make_session(auto_opened=False))

    assert calls == []


@_WINDOWS_ONLY
def test_close_home_ignores_invalid_handle(monkeypatch):
    calls: list[int] = []
    make_service(monkeypatch, calls).close_home(make_session(auto_opened=True, handle=0))

    assert calls == []


def test_capture_home_tab_tolerates_missing_method():
    assert _capture_home_tab(SimpleNamespace()) is None


def test_capture_home_tab_swallows_errors():
    def _boom() -> None:
        raise RuntimeError("boom")

    assert _capture_home_tab(SimpleNamespace(capture_home_tab=_boom)) is None


def test_capture_home_tab_returns_active():
    home = object()
    tabs = SimpleNamespace(capture_home_tab=lambda: home)

    assert _capture_home_tab(tabs) is home


def test_ensure_home_tab_active_skips_without_home_tab():
    assert _ensure_home_tab_active(SimpleNamespace(), None) is None


def test_ensure_home_tab_active_skips_missing_method():
    assert _ensure_home_tab_active(SimpleNamespace(), object()) is None


def test_ensure_home_tab_active_passes_timeout_and_result():
    seen: dict = {}

    def _ensure(home_tab, *, timeout_seconds):
        seen["home"] = home_tab
        seen["timeout"] = timeout_seconds
        return True

    home = object()
    tabs = SimpleNamespace(ensure_home_tab_active=_ensure)

    assert _ensure_home_tab_active(tabs, home) is True
    assert seen == {"home": home, "timeout": 3.0}


def test_ensure_home_tab_active_swallows_errors():
    def _boom(*_args, **_kwargs):
        raise RuntimeError("boom")

    tabs = SimpleNamespace(ensure_home_tab_active=_boom)

    assert _ensure_home_tab_active(tabs, object()) is None