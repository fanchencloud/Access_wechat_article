"""Task 11：Linux 重请求兜底通路（G4）与 Windows 回放路径基线。

spike C7 已验证：公开参数（__biz/mid/idx/sn/chksm）+ Chrome UA → 200
完整 HTML（无需微信登录态 key/sessionid）。Windows 回放路径逐字节不动，
本文件同时钉住其基线行为。
"""
from __future__ import annotations

import json
from typing import Any

import pytest

from src.modules.request.article_html_requester import (
    ArticleHtmlRequestError,
    _normalize_replay_headers,
    request_linux_fallback_article_html,
)
from src.modules.request.chrome_headers import (
    CHROME_USER_AGENT,
    WECHAT_BROWSER_USER_AGENT,
    build_fallback_document_headers,
    build_public_params_article_url,
    build_wechat_document_headers,
)


RAW_URL = (
    "https://mp.weixin.qq.com/s?__biz=MzAx&mid=1&idx=1&sn=632d&chksm=8129"
    "&scene=126&sessionid=1797&key=daf9&clicktime=1797&enterid=1797"
)
PUBLIC_URL_EXPECTED = (
    "https://mp.weixin.qq.com/s?__biz=MzAx&mid=1&idx=1&sn=632d&chksm=8129"
)


class FakeResponse:
    def __init__(
        self,
        status: int = 200,
        content: bytes = b"<html>article</html>",
        headers: dict | None = None,
    ) -> None:
        self.status_code = status
        self.content = content
        self.headers = headers or {"Content-Type": "text/html; charset=utf-8"}


class FakeRequestGet:
    def __init__(self, response: Any) -> None:
        self.response = response
        self.calls: list[dict] = []

    def __call__(self, url: str, **kwargs: Any) -> Any:
        self.calls.append({"url": url, **kwargs})
        return self.response


def test_public_params_url_strips_session_keys():
    assert build_public_params_article_url(RAW_URL) == PUBLIC_URL_EXPECTED


def test_public_params_url_keeps_parameter_order_and_handles_missing():
    url = "https://mp.weixin.qq.com/s?mid=2&__biz=B&sn=S&key=leak"

    assert build_public_params_article_url(url) == (
        "https://mp.weixin.qq.com/s?mid=2&__biz=B&sn=S"
    )


def test_fallback_headers_use_chrome_ua_not_wechat():
    headers = build_fallback_document_headers()

    assert "MicroMessenger" not in headers["User-Agent"]
    assert headers["User-Agent"] == CHROME_USER_AGENT


def test_windows_replay_path_untouched():
    # 微信 UA 回放头保持不变（Windows 路径逐字节不动的基线）。
    assert "MicroMessenger" in build_wechat_document_headers()["User-Agent"]

    replay = _normalize_replay_headers(
        {
            "user-agent": "MicroMessenger/3.0",
            "referer": "https://mp.weixin.qq.com/",
            "cookie": "sessionid=1",
            "sec-fetch-mode": "navigate",
            "bogus": "x",
        }
    )
    # user-agent 不在安全覆写集 → 保持微信 UA；白名单头保留，其余丢弃。
    assert replay["User-Agent"] == WECHAT_BROWSER_USER_AGENT
    assert replay["Referer"] == "https://mp.weixin.qq.com/"
    assert replay["Cookie"] == "sessionid=1"
    assert "Bogus" not in replay


def test_linux_fallback_requests_public_params_with_chrome_ua():
    recorder = FakeRequestGet(FakeResponse())

    prepared = request_linux_fallback_article_html(
        RAW_URL,
        timeout_seconds=5.0,
        request_get=recorder,
    )

    assert len(recorder.calls) == 1
    assert recorder.calls[0]["url"] == PUBLIC_URL_EXPECTED
    assert "MicroMessenger" not in recorder.calls[0]["headers"]["User-Agent"]
    assert prepared.html == "<html>article</html>"
    assert prepared.html_source == "linux_fallback_request"
    # 异常与证据都不得携带临时凭据（key/sessionid）。
    assert "daf9" not in json.dumps(prepared.request_evidence, ensure_ascii=False)
    assert "sessionid" not in json.dumps(prepared.request_evidence, ensure_ascii=False)


def test_linux_fallback_raises_without_leaking_session_keys():
    recorder = FakeRequestGet(FakeResponse(status=403))

    with pytest.raises(ArticleHtmlRequestError) as excinfo:
        request_linux_fallback_article_html(
            RAW_URL,
            timeout_seconds=5.0,
            request_get=recorder,
        )

    message = str(excinfo.value)
    assert "403" in message
    assert "daf9" not in message
    assert "sessionid" not in message


def test_linux_fallback_rejects_non_article_url():
    with pytest.raises(ArticleHtmlRequestError):
        request_linux_fallback_article_html(
            "https://mp.weixin.qq.com/mp/profile_ext?action=home",
            timeout_seconds=5.0,
            request_get=FakeRequestGet(FakeResponse()),
        )