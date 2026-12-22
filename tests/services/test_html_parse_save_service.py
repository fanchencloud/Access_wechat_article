"""HtmlParseSaveService：正文缺失按 SKIPPED 上报，其余解析/请求错误仍为失败。"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from src.domain.enums import CaptureType, ErrorCode, TaskStatus
from src.domain.models import ArticleTarget, MitmCaptureResult, TaskContext
from src.modules.request.article_html_requester import (
    ArticleHtmlRequestError,
    PreparedArticleHtml,
)
from src.services.capture.html_parse_save_service import HtmlParseSaveService


BODY_LESS_HTML = "<html><body><div>分享了一个链接</div></body></html>"
BODY_WITHOUT_FIELDS_HTML = (
    '<html><body><div id="js_content">'
    "<p>这是一段足够长的正文内容</p></div></body></html>"
)


class _FakeRequester:
    def __init__(self, html: str | None = None, error: Exception | None = None) -> None:
        self._html = html
        self._error = error

    def prepare(self, capture: Any, *, timeout_seconds: float) -> PreparedArticleHtml:
        del capture, timeout_seconds
        if self._error is not None:
            raise self._error
        assert self._html is not None
        return PreparedArticleHtml(
            html=self._html,
            html_source="test_source",
            request_evidence={},
        )


def _make_context(tmp_path: Path) -> TaskContext:
    return TaskContext(
        task_id="t",
        proxy_lease_id="l",
        db_path=tmp_path / "db.sqlite3",
        storage_root=tmp_path / "storages",
        temp_dir=tmp_path / "temp",
        started_at=datetime.now(),
    )


def _make_target() -> ArticleTarget:
    return ArticleTarget(
        account_name="测试账号",
        title="测试文章",
        click_x=0,
        click_y=0,
        home_window_handle=1,
        fingerprint="fp",
    )


def _make_capture() -> MitmCaptureResult:
    return MitmCaptureResult(
        task_id="t",
        attempt_id="a",
        status=TaskStatus.SUCCESS,
        capture_type=CaptureType.NONE,
        reference={"url": "https://mp.weixin.qq.com/s/TESTslug"},
    )


def _save(service: HtmlParseSaveService, tmp_path: Path):
    return service.save(
        context=_make_context(tmp_path),
        target=_make_target(),
        capture_result=_make_capture(),
        attempt_started_at=datetime.now(),
        duration_seconds=1.0,
        request_timeout_seconds=5.0,
    )


def test_body_missing_returns_skipped_instead_of_failure(tmp_path):
    service = HtmlParseSaveService(requester=_FakeRequester(html=BODY_LESS_HTML))
    result = _save(service, tmp_path)
    assert result.status is TaskStatus.SKIPPED
    assert result.data is None
    assert result.error_code is None
    assert "已跳过" in result.message


def test_missing_fields_stays_parse_failure(tmp_path):
    service = HtmlParseSaveService(
        requester=_FakeRequester(html=BODY_WITHOUT_FIELDS_HTML)
    )
    result = _save(service, tmp_path)
    assert result.status is TaskStatus.FAILED
    assert result.error_code is ErrorCode.PARSE_FAILED
    assert "缺少必要字段" in result.message


def test_request_failure_stays_reference_request_failed(tmp_path):
    service = HtmlParseSaveService(
        requester=_FakeRequester(error=ArticleHtmlRequestError("boom"))
    )
    result = _save(service, tmp_path)
    assert result.status is TaskStatus.FAILED
    assert result.error_code is ErrorCode.REFERENCE_REQUEST_FAILED
    assert "boom" in result.message