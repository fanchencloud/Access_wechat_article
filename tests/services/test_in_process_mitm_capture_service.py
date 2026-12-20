"""InProcessMitmCaptureService/InProcessMitmAttempt：CA 守卫与等待捕获。

背景（2026-12-20 bjwrsa 批量测试）：
- 两篇文章都在标签确认后随即关标签，缓冲区以空结果冻结——需要
  wait_for_capture 在关标签前轮询缓冲区；
- .mitmproxy 重新生成后信任库里仍是旧 CA 指纹，微信 TLS 必失败——
  start_attempt 需要在 Windows 上先确保当前 CA 已装入用户根证书库。
"""
from __future__ import annotations

from pathlib import Path

import pytest

import src.services.capture.in_process_mitm_capture_service as service_module
from src.services.capture.in_process_mitm_capture_service import (
    InProcessMitmCaptureError,
    InProcessMitmCaptureService,
    InProcessMitmAttempt,
)
from src.modules.proxy.proxy_state import ProxySessionState, ProxySnapshot


class _FakeBuffer:
    def __init__(self, *, has_html: bool = False, has_reference: bool = False):
        self.has_html = has_html
        self.has_reference = has_reference


class _FakeLifecycle:
    """模拟 ProxyLifecycle 顺序：start 先拉起 listener（副作用在此发生）。"""

    def __init__(self, **kwargs):
        self.started = False
        self.stop_calls = 0
        self._listener = kwargs.get("listener")

    def start(self):
        listener = self._listener
        if listener is not None:
            listener.start()
        self.started = True
        return ProxySessionState(
            proxy_lease_id="lease-1",
            proxy_address="127.0.0.1:18000",
            snapshot=ProxySnapshot(enabled=False),
            listen_started_at=0.0,
        )

    def stop(self):
        self.stop_calls += 1


class _FakeCaStore:
    def __init__(self, *, raises: bool = False):
        self.calls: list[Path] = []
        self._raises = raises

    def ensure_installed(self, path):
        self.calls.append(Path(path))
        if self._raises:
            raise RuntimeError("boom")


def _make_service(*, ca_store=None, listener_extra=None):
    listener_kwargs = dict(listener_extra or {})

    class _Listener:
        def __init__(self, **kwargs):
            merged = dict(kwargs)
            merged.update(listener_kwargs)
            self.kwargs = merged

        def start(self):
            if self.kwargs.get("generate_ca"):
                confdir = Path(str(self.kwargs["confdir"]))
                confdir.mkdir(parents=True, exist_ok=True)
                confdir.joinpath("mitmproxy-ca-cert.cer").write_bytes(b"generated-ca")
            return 0.0

        def stop(self):
            return None

    lifecycle_holder: dict[str, _FakeLifecycle] = {}

    def _lifecycle_factory(**kwargs):
        lifecycle = _FakeLifecycle(**kwargs)
        lifecycle_holder["lifecycle"] = lifecycle
        return lifecycle

    service = InProcessMitmCaptureService(
        listener_factory=_Listener,
        system_proxy_factory=lambda: object(),
        lifecycle_factory=_lifecycle_factory,
        windows_ca_store_factory=(lambda: ca_store) if ca_store is not None else None,
    )
    return service, lifecycle_holder


def _capture_config(tmp_path: Path, **overrides) -> dict:
    config = {
        "host": "127.0.0.1",
        "port": 18000,
        "confdir": str(tmp_path / ".mitmproxy"),
        "ready_timeout_seconds": 1.0,
        "shutdown_timeout_seconds": 1.0,
    }
    config.update(overrides)
    return config


def _start(service, tmp_path: Path, **overrides):
    return service.start_attempt(
        task_id="t",
        attempt_id="a",
        proxy_lease_id="lease-1",
        proxy_address="127.0.0.1:18000",
        capture_config=_capture_config(tmp_path, **overrides),
    )


# ---- wait_for_capture ----


def test_wait_for_capture_returns_true_when_html_present():
    attempt = InProcessMitmAttempt(
        buffer=_FakeBuffer(has_html=True),
        lifecycle=None,
        session_state=None,
        sleep=lambda _seconds: None,
    )
    assert attempt.wait_for_capture(timeout_seconds=5.0) is True


def test_wait_for_capture_times_out_without_content():
    attempt = InProcessMitmAttempt(
        buffer=_FakeBuffer(),
        lifecycle=None,
        session_state=None,
        sleep=lambda _seconds: None,
    )
    assert attempt.wait_for_capture(timeout_seconds=0.05, poll_interval_seconds=0.01) is False


def test_wait_for_capture_grace_after_reference_then_true():
    buffer = _FakeBuffer()

    def _sleep(_seconds):
        # 第一轮 sleep 时 reference 到达；宽限过后即使没有 HTML 也返回。
        buffer.has_reference = True

    attempt = InProcessMitmAttempt(
        buffer=buffer,
        lifecycle=None,
        session_state=None,
        sleep=_sleep,
    )
    assert (
        attempt.wait_for_capture(
            timeout_seconds=5.0,
            poll_interval_seconds=0.01,
            reference_grace_seconds=0.0,
        )
        is True
    )


def test_wait_for_capture_on_closed_attempt_returns_false():
    class _NullLifecycle:
        def stop(self):
            return None

    attempt = InProcessMitmAttempt(
        buffer=_FakeBuffer(has_html=True),
        lifecycle=_NullLifecycle(),
        session_state=None,
        sleep=lambda _seconds: None,
    )
    attempt.cancel()
    assert attempt.wait_for_capture(timeout_seconds=1.0) is False


# ---- Windows CA 守卫 ----


def test_start_attempt_ensures_existing_ca_before_lifecycle(monkeypatch, tmp_path):
    monkeypatch.setattr(service_module.platform, "system", lambda: "Windows")
    ca_path = tmp_path / ".mitmproxy" / "mitmproxy-ca-cert.cer"
    ca_path.parent.mkdir(parents=True)
    ca_path.write_bytes(b"existing-ca")
    ca_store = _FakeCaStore()
    service, lifecycle_holder = _make_service(ca_store=ca_store)

    _start(service, tmp_path, ca_cert_path=str(ca_path))

    assert ca_store.calls == [ca_path]
    assert lifecycle_holder["lifecycle"].started is True


def test_start_attempt_installs_generated_ca_after_first_listen(monkeypatch, tmp_path):
    monkeypatch.setattr(service_module.platform, "system", lambda: "Windows")
    ca_store = _FakeCaStore()
    service, lifecycle_holder = _make_service(
        ca_store=ca_store, listener_extra={"generate_ca": True}
    )

    _start(service, tmp_path)  # confdir 初始无 CA 文件。

    generated = tmp_path / ".mitmproxy" / "mitmproxy-ca-cert.cer"
    assert ca_store.calls == [generated]
    assert lifecycle_holder["lifecycle"].started is True


def test_start_attempt_raises_when_ca_install_fails_before_proxy(monkeypatch, tmp_path):
    monkeypatch.setattr(service_module.platform, "system", lambda: "Windows")
    ca_path = tmp_path / ".mitmproxy" / "mitmproxy-ca-cert.cer"
    ca_path.parent.mkdir(parents=True)
    ca_path.write_bytes(b"existing-ca")
    service, lifecycle_holder = _make_service(ca_store=_FakeCaStore(raises=True))

    with pytest.raises(RuntimeError):
        _start(service, tmp_path, ca_cert_path=str(ca_path))

    # 安装失败发生在代理开启之前：没有生命周期需要清理。
    assert lifecycle_holder["lifecycle"].started is False


def test_start_attempt_stops_lifecycle_when_generated_ca_install_fails(
    monkeypatch, tmp_path
):
    monkeypatch.setattr(service_module.platform, "system", lambda: "Windows")
    service, lifecycle_holder = _make_service(
        ca_store=_FakeCaStore(raises=True), listener_extra={"generate_ca": True}
    )

    with pytest.raises(InProcessMitmCaptureError):
        _start(service, tmp_path)

    assert lifecycle_holder["lifecycle"].stop_calls == 1


def test_start_attempt_skips_ca_guard_on_non_windows(monkeypatch, tmp_path):
    monkeypatch.setattr(service_module.platform, "system", lambda: "Linux")
    ca_path = tmp_path / ".mitmproxy" / "mitmproxy-ca-cert.cer"
    ca_path.parent.mkdir(parents=True)
    ca_path.write_bytes(b"existing-ca")
    ca_store = _FakeCaStore()
    service, _lifecycle_holder = _make_service(ca_store=ca_store)

    _start(service, tmp_path, ca_cert_path=str(ca_path))

    assert ca_store.calls == []


def test_start_attempt_without_ca_factory_preserves_legacy_behavior(monkeypatch, tmp_path):
    monkeypatch.setattr(service_module.platform, "system", lambda: "Windows")
    service, lifecycle_holder = _make_service(ca_store=None)

    attempt = _start(service, tmp_path)

    assert isinstance(attempt, InProcessMitmAttempt)
    assert lifecycle_holder["lifecycle"].started is True


def test_resolve_ca_cert_path_prefers_configured_value(tmp_path):
    confdir = tmp_path / ".mitmproxy"
    assert (
        InProcessMitmCaptureService._resolve_ca_cert_path(
            {"ca_cert_path": str(tmp_path / "custom" / "ca.cer")}, confdir
        )
        == tmp_path / "custom" / "ca.cer"
    )
    assert (
        InProcessMitmCaptureService._resolve_ca_cert_path({}, confdir)
        == confdir / "mitmproxy-ca-cert.cer"
    )