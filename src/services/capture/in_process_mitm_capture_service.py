from __future__ import annotations

import platform
from pathlib import Path
import time
from collections.abc import Callable
from typing import Any, Mapping, Protocol

from src.domain.models import MitmCaptureResult
from src.modules.proxy.capture_buffer import CaptureBuffer
from src.modules.proxy.mitmproxy_listener import MitmproxyListener
from src.modules.proxy.proxy_lifecycle import ProxyLifecycle
from src.modules.proxy.proxy_state import ProxySessionState
from src.modules.system.windows_system_proxy import WindowsSystemProxy

# reference 先到时再留给 HTML 正文的宽限：文档响应通常紧随请求到达，
# 但响应体经代理落缓冲区可能稍慢（关标签前多等一会儿，捕获类型才不降级）。
_HTML_GRACE_AFTER_REFERENCE_SECONDS = 1.5


class InProcessMitmCaptureError(RuntimeError):
    """进程内 MITM 捕获生命周期失败。"""


class MitmListenerFactory(Protocol):
    def __call__(self, **kwargs: Any) -> Any: ...


class SystemProxyFactory(Protocol):
    def __call__(self) -> Any: ...


class InProcessMitmCaptureService:
    """在当前 Huey 任务线程内执行一次 MITM 捕获，不再额外创建子进程。"""

    def __init__(
        self,
        *,
        listener_factory: MitmListenerFactory = MitmproxyListener,
        system_proxy_factory: SystemProxyFactory = WindowsSystemProxy,
        lifecycle_factory: Any = ProxyLifecycle,
        buffer_factory: Any = CaptureBuffer,
        windows_ca_store_factory: Callable[[], Any] | None = None,
    ) -> None:
        self._listener_factory = listener_factory
        self._system_proxy_factory = system_proxy_factory
        self._lifecycle_factory = lifecycle_factory
        self._buffer_factory = buffer_factory
        self._windows_ca_store_factory = windows_ca_store_factory

    def start_attempt(
        self,
        *,
        task_id: str,
        attempt_id: str,
        proxy_lease_id: str,
        proxy_address: str,
        capture_config: Mapping[str, Any],
    ) -> InProcessMitmAttempt:
        """同步启动 MITM listener 和系统代理，并返回本次捕获句柄。"""

        buffer = self._buffer_factory(task_id=task_id, attempt_id=attempt_id)
        listener = self._listener_factory(
            host=str(capture_config.get("host") or "127.0.0.1"),
            port=int(capture_config.get("port") or 18000),
            confdir=Path(str(capture_config.get("confdir") or ".mitmproxy")),
            ssl_insecure=bool(capture_config.get("ssl_insecure", True)),
            buffer=buffer,
            ready_timeout_seconds=float(capture_config.get("ready_timeout_seconds") or 10.0),
            shutdown_timeout_seconds=float(
                capture_config.get("shutdown_timeout_seconds") or 3.0
            ),
        )
        lifecycle = self._lifecycle_factory(
            listener=listener,
            system_proxy=self._system_proxy_factory(),
            proxy_address=proxy_address,
            proxy_lease_id=proxy_lease_id,
            publish_snapshot=lambda _snapshot: None,
        )
        confdir = Path(str(capture_config.get("confdir") or ".mitmproxy"))
        ca_path = self._resolve_ca_cert_path(capture_config, confdir)
        ca_store = self._windows_ca_store()
        ca_file_existed = ca_path.is_file()
        if ca_store is not None and ca_file_existed:
            # CA 文件已在：先确认受信再开代理。.mitmproxy 重新生成后新 CA
            # 与信任库旧指纹不一致时，微信 TLS 必失败、捕获静默为空
            # （2026-12-20 实证），启动前修复优于事后归因。
            ca_store.ensure_installed(ca_path)
        try:
            session_state = lifecycle.start()
        except Exception as exc:
            raise InProcessMitmCaptureError(f"进程内 MITM 启动失败：{exc}") from exc
        if ca_store is not None and not ca_file_existed:
            # 首次运行：监听器刚在 confdir 生成 CA，立即补装进信任库，
            # 否则本次 TLS 握手必失败。安装失败按硬失败处理——继续跑也
            # 只能得到空捕获，明确报错优于静默。
            generated = next(
                (
                    candidate
                    for candidate in (
                        ca_path,
                        ca_path.parent / "mitmproxy-ca-cert.pem",
                    )
                    if candidate.is_file()
                ),
                None,
            )
            if generated is not None:
                try:
                    ca_store.ensure_installed(generated)
                except Exception as exc:
                    try:
                        lifecycle.stop()
                    except Exception:
                        pass
                    raise InProcessMitmCaptureError(
                        f"MITM CA 证书安装失败，本次捕获将无法通过 TLS 校验：{exc}"
                    ) from exc
        return InProcessMitmAttempt(
            buffer=buffer,
            lifecycle=lifecycle,
            session_state=session_state,
        )

    def _windows_ca_store(self) -> Any | None:
        """Windows 且装配了 store 工厂时返回实例；其它平台/未装配返回 None。"""

        if self._windows_ca_store_factory is None or platform.system() != "Windows":
            return None
        return self._windows_ca_store_factory()

    @staticmethod
    def _resolve_ca_cert_path(capture_config: Mapping[str, Any], confdir: Path) -> Path:
        configured = str(capture_config.get("ca_cert_path") or "").strip()
        if configured:
            return Path(configured)
        return confdir / "mitmproxy-ca-cert.cer"


class InProcessMitmAttempt:
    """当前进程内的一次 MITM 捕获尝试。"""

    def __init__(
        self,
        *,
        buffer: CaptureBuffer,
        lifecycle: Any,
        session_state: ProxySessionState,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._buffer = buffer
        self._lifecycle = lifecycle
        self._session_state = session_state
        self._closed = False
        self._sleep = sleep

    def wait_ready(self, *, timeout_seconds: float) -> dict[str, Any]:
        """兼容原子进程句柄接口；start_attempt 返回时已经 READY。"""

        del timeout_seconds
        return {
            "proxy_lease_id": self._session_state.proxy_lease_id,
            "proxy_address": self._session_state.proxy_address,
            "listen_started_at": self._session_state.listen_started_at,
        }

    def wait_for_capture(
        self,
        *,
        timeout_seconds: float,
        poll_interval_seconds: float = 0.1,
        reference_grace_seconds: float = _HTML_GRACE_AFTER_REFERENCE_SECONDS,
    ) -> bool:
        """轮询缓冲区直到捕获到文章 HTML（或 reference 后短暂宽限）；返回是否得到内容。

        文章标签确认后 HTML 响应可能仍在传输中；立即关标签会让缓冲区
        以空结果冻结（2026-12-20 bjwrsa 批量测试实证：两篇文章都在标题
        确认后随即关闭，零捕获）。reference 先到时再宽限
        reference_grace_seconds 秒等 HTML 正文，避免捕获类型无谓降级
        为 reference。
        """

        if self._closed:
            return False
        deadline = time.monotonic() + max(0.0, float(timeout_seconds))
        interval = min(max(0.01, float(poll_interval_seconds)), 1.0)
        grace = max(0.0, float(reference_grace_seconds))
        reference_seen_at: float | None = None
        while True:
            if self._buffer.has_html:
                return True
            if self._buffer.has_reference:
                if reference_seen_at is None:
                    reference_seen_at = time.monotonic()
                elif time.monotonic() - reference_seen_at >= grace:
                    return True
            now = time.monotonic()
            if now >= deadline:
                return False
            self._sleep(min(interval, max(0.0, deadline - now)))

    def stop_capture(self, *, timeout_seconds: float) -> MitmCaptureResult:
        """冻结捕获结果，并按系统代理优先、MITM 随后的顺序关闭。"""

        del timeout_seconds
        if self._closed:
            raise InProcessMitmCaptureError("进程内 MITM 捕获已经结束")
        result: MitmCaptureResult | None = None
        close_error: Exception | None = None
        try:
            result = self._buffer.freeze()
        finally:
            try:
                self._lifecycle.stop()
            except Exception as exc:
                close_error = exc
            self._closed = True
        if close_error is not None:
            raise InProcessMitmCaptureError(f"进程内 MITM 关闭失败：{close_error}") from close_error
        return result

    def cancel(self) -> None:
        if self._closed:
            return
        try:
            self._lifecycle.stop()
        finally:
            self._closed = True


__all__ = [
    "InProcessMitmAttempt",
    "InProcessMitmCaptureError",
    "InProcessMitmCaptureService",
]
