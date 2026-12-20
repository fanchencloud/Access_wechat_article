from __future__ import annotations

from threading import Lock
import time
from typing import Any, Mapping

from src.domain.models import MitmCaptureResult

# 流量诊断明细上限：只用于失败归因，总量始终计数，明细截断防内存膨胀。
TRAFFIC_DIAGNOSTIC_LIMIT = 60


class CaptureBuffer:
    """保存一次采集尝试的 MITM 回调结果。

    该对象只在当前 MITM 子进程内使用。reference 是兜底证据，不能让捕获
    提前结束；只有主进程发出 STOP_CAPTURE 后，调用 ``freeze`` 才确定结果。

    除匹配命中的 capture_events 外还记录全量流量诊断（host+path，无查询
    串）：未匹配流量此前零痕迹，无法区分「流量没到代理」与「到了但被
    匹配器拒绝」（2026-12-20 bjwrsa 批量测试两篇文章零捕获无从归因）。
    """

    def __init__(self, *, task_id: str, attempt_id: str) -> None:
        if not task_id.strip() or not attempt_id.strip():
            raise ValueError("task_id 和 attempt_id 不能为空")
        self._task_id = task_id
        self._attempt_id = attempt_id
        self._reference: dict[str, Any] | None = None
        self._html: str | None = None
        self._reference_summary: dict[str, Any] = {}
        self._html_summary: dict[str, Any] = {}
        self._started_at = time.monotonic()
        self._capture_events: list[dict[str, Any]] = []
        self._traffic: list[dict[str, Any]] = []
        self._traffic_total = 0
        self._traffic_error_count = 0
        self._frozen_result: MitmCaptureResult | None = None
        self._lock = Lock()

    @property
    def task_id(self) -> str:
        return self._task_id

    @property
    def attempt_id(self) -> str:
        return self._attempt_id

    @property
    def frozen(self) -> bool:
        with self._lock:
            return self._frozen_result is not None

    @property
    def has_reference(self) -> bool:
        with self._lock:
            return self._reference is not None

    @property
    def has_html(self) -> bool:
        with self._lock:
            return self._html is not None

    @property
    def capture_events(self) -> tuple[dict[str, Any], ...]:
        with self._lock:
            return tuple(dict(event) for event in self._capture_events)

    @property
    def traffic_diagnostics(self) -> tuple[dict[str, Any], ...]:
        with self._lock:
            return tuple(dict(item) for item in self._traffic)

    def record_traffic(self, *, host: str, path: str = "", error: bool = False) -> None:
        """记录每个到达代理的请求 host+path（仅诊断；不存查询串与头部）。

        ``error=True`` 表示 TLS/握手失败等流程错误。明细条数超过
        TRAFFIC_DIAGNOSTIC_LIMIT 后只累计总数。
        """
        host_text = str(host or "").strip()[:80]
        if not host_text and not error:
            return
        with self._lock:
            self._traffic_total += 1
            if error:
                self._traffic_error_count += 1
            if len(self._traffic) < TRAFFIC_DIAGNOSTIC_LIMIT:
                self._traffic.append(
                    {
                        "host": host_text,
                        "path": str(path or "").strip()[:80],
                        "error": bool(error),
                        "elapsed_seconds": _elapsed_since(self._started_at),
                    }
                )

    def traffic_summary(self) -> str:
        """一句话代理观察摘要；捕获失败消息附加它用于归因。"""
        with self._lock:
            return self._traffic_summary_locked()

    def _traffic_summary_locked(self) -> str:
        total = self._traffic_total
        errors = self._traffic_error_count
        if total == 0 and errors == 0:
            return "监听期内 0 个请求经过代理"
        host_counts: dict[str, int] = {}
        for item in self._traffic:
            if item.get("error"):
                continue
            host = str(item.get("host") or "")
            if host:
                host_counts[host] = host_counts.get(host, 0) + 1
        top = sorted(host_counts.items(), key=lambda pair: (-pair[1], pair[0]))[:3]
        summary = f"监听期内 {total} 条代理请求记录"
        if top:
            summary += "：" + "、".join(f"{host} ×{count}" for host, count in top)
        if errors:
            summary += f"；其中 {errors} 条为 TLS/握手错误"
            error_hosts = sorted(
                {
                    str(item.get("host") or "")
                    for item in self._traffic
                    if item.get("error") and item.get("host")
                }
            )[:3]
            if error_hosts:
                summary += f"（{'、'.join(error_hosts)}）"
        return summary

    def record_reference(
        self,
        reference: Mapping[str, Any],
        *,
        request_summary: Mapping[str, Any] | None = None,
    ) -> bool:
        """记录第一次有效 reference；已冻结或已有值时不覆盖。"""
        data = dict(reference)
        if not str(data.get("url", "")).strip():
            return False
        with self._lock:
            if self._frozen_result is not None or self._reference is not None:
                return False
            self._reference = data
            self._reference_summary = dict(request_summary or {})
            self._capture_events.append(
                {
                    "name": "捕获 reference",
                    "elapsed_seconds": _elapsed_since(self._started_at),
                    "result": "已得到 reference，继续等待 HTML",
                    "capture_type_after_event": "reference",
                }
            )
            return True

    def record_html(
        self,
        html: str,
        *,
        request_summary: Mapping[str, Any] | None = None,
    ) -> bool:
        """记录第一次有效 HTML；HTML 会在最终结果中覆盖 capture_type。"""
        content = str(html or "")
        if not content.strip():
            return False
        with self._lock:
            if self._frozen_result is not None or self._html is not None:
                return False
            had_reference = self._reference is not None
            self._html = content
            self._html_summary = dict(request_summary or {})
            self._capture_events.append(
                {
                    "name": "捕获 HTML",
                    "elapsed_seconds": _elapsed_since(self._started_at),
                    "result": "已得到 HTML，最终捕获类型升级为 html" if had_reference else "已得到 HTML",
                    "capture_type_after_event": "html",
                }
            )
            return True

    def freeze(self) -> MitmCaptureResult:
        """冻结本次捕获并返回稳定结果；重复调用返回同一个对象。"""
        with self._lock:
            if self._frozen_result is not None:
                return self._frozen_result

            if self._html is not None or self._reference is not None:
                summary = self._html_summary if self._html is not None else self._reference_summary
                self._frozen_result = MitmCaptureResult.success(
                    task_id=self._task_id,
                    attempt_id=self._attempt_id,
                    html=self._html,
                    reference=self._reference,
                    request_summary=summary,
                    capture_events=tuple(self._capture_events),
                )
            else:
                self._frozen_result = MitmCaptureResult.failed(
                    task_id=self._task_id,
                    attempt_id=self._attempt_id,
                    error_stage="mitm_capture",
                    error_message=(
                        "文章窗口已关闭，但未捕获到 HTML 或 reference"
                        f"（{self._traffic_summary_locked()}）"
                    ),
                    capture_events=tuple(self._capture_events),
                )
            return self._frozen_result


def _elapsed_since(started_at: float) -> float:
    return round(max(0.0, time.monotonic() - started_at), 3)
