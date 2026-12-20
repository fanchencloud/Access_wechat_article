"""捕获流量诊断：全量 host+path 记录、失败消息摘要、addon 错误钩子。

背景（2026-12-20 bjwrsa 批量测试）：两篇文章都在标签确认后零捕获关闭，
但 addon 只记录匹配命中的请求，「流量没到代理」「到了但 TLS 失败」
「到了但匹配器拒绝」三种根因在日志里毫无区分度。
"""
from __future__ import annotations

from src.modules.proxy.capture_buffer import (
    TRAFFIC_DIAGNOSTIC_LIMIT,
    CaptureBuffer,
)
from src.modules.proxy.mitmproxy_listener import (
    WechatArticleCaptureAddon,
    _url_host_path,
)


class _StubMatcher:
    """匹配器替身：一律不命中，聚焦流量记录本身。"""

    def match_reference(self, *args, **kwargs):
        return None

    def match_html_response(self, *args, **kwargs):
        return None


class _FakeRequest:
    def __init__(self, url: str, *, method: str = "GET", headers=None):
        self.pretty_url = url
        self.method = method
        self.headers = headers if headers is not None else {}


class _FakeFlow:
    def __init__(self, request):
        self.request = request
        self.response = None


def test_record_traffic_caps_details_but_counts_total():
    buffer = CaptureBuffer(task_id="t", attempt_id="a")
    total = TRAFFIC_DIAGNOSTIC_LIMIT + 10
    for index in range(total):
        buffer.record_traffic(host=f"host{index}.example.com", path="/x")

    assert len(buffer.traffic_diagnostics) == TRAFFIC_DIAGNOSTIC_LIMIT
    summary = buffer.traffic_summary()
    assert f"监听期内 {total} 条代理请求记录" in summary


def test_traffic_summary_lists_top_hosts_and_error_count():
    buffer = CaptureBuffer(task_id="t", attempt_id="a")
    for _ in range(3):
        buffer.record_traffic(host="mp.weixin.qq.com", path="/s")
    buffer.record_traffic(host="sz_ext.weixin.qq.com", path="/mp/getappmsgext")
    buffer.record_traffic(host="", path="", error=True)

    summary = buffer.traffic_summary()
    assert "mp.weixin.qq.com ×3" in summary
    assert "sz_ext.weixin.qq.com ×1" in summary
    assert "1 条为 TLS/握手错误" in summary


def test_empty_traffic_summary_says_zero():
    buffer = CaptureBuffer(task_id="t", attempt_id="a")
    assert buffer.traffic_summary() == "监听期内 0 个请求经过代理"


def test_record_traffic_ignores_empty_host_without_error():
    buffer = CaptureBuffer(task_id="t", attempt_id="a")
    buffer.record_traffic(host="", path="")
    assert buffer.traffic_summary() == "监听期内 0 个请求经过代理"


def test_freeze_failure_message_includes_traffic_summary():
    buffer = CaptureBuffer(task_id="t", attempt_id="a")
    buffer.record_traffic(host="mp.weixin.qq.com", path="/s")

    result = buffer.freeze()

    assert "文章窗口已关闭，但未捕获到 HTML 或 reference" in result.error_message
    assert "监听期内 1 条代理请求记录：mp.weixin.qq.com ×1" in result.error_message


def test_freeze_failure_message_without_traffic_says_zero():
    buffer = CaptureBuffer(task_id="t", attempt_id="a")

    result = buffer.freeze()

    assert "（监听期内 0 个请求经过代理）" in result.error_message


def test_addon_request_records_unmatched_traffic():
    buffer = CaptureBuffer(task_id="t", attempt_id="a")
    addon = WechatArticleCaptureAddon(buffer=buffer, matcher=_StubMatcher())

    addon.request(_FakeFlow(_FakeRequest("https://sz_ext.weixin.qq.com/mp/getappmsgext?x=1")))

    diagnostics = buffer.traffic_diagnostics
    assert len(diagnostics) == 1
    assert diagnostics[0]["host"] == "sz_ext.weixin.qq.com"
    assert diagnostics[0]["path"] == "/mp/getappmsgext"
    assert not diagnostics[0]["error"]
    assert not buffer.has_reference


def test_addon_error_hook_records_tls_error():
    buffer = CaptureBuffer(task_id="t", attempt_id="a")
    addon = WechatArticleCaptureAddon(buffer=buffer, matcher=_StubMatcher())

    addon.error(_FakeFlow(_FakeRequest("mp.weixin.qq.com:443")))

    summary = buffer.traffic_summary()
    assert "mp.weixin.qq.com" in summary
    assert "TLS/握手错误" in summary


def test_url_host_path_handles_full_url_and_connect_form():
    assert _url_host_path("https://mp.weixin.qq.com/s?__biz=x#frag") == (
        "mp.weixin.qq.com",
        "/s",
    )
    assert _url_host_path("mp.weixin.qq.com:443") == ("mp.weixin.qq.com", "")
    assert _url_host_path("") == ("", "")