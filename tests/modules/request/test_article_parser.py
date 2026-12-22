"""文章解析器：正文缺失（分享/链接类文章）与普通解析失败必须是可区分的异常。"""
from __future__ import annotations

import pytest

from src.modules.request.article_parser import (
    ArticleBodyMissingError,
    ArticleParseError,
    WechatArticleParser,
    _has_valid_article_body,
)


BODY_LESS_HTML = (
    "<html><head><title>转发</title></head>"
    "<body><div>分享了一个链接</div></body></html>"
)
BODY_WITHOUT_FIELDS_HTML = (
    '<html><body><div id="js_content">'
    "<p>这是一段足够长的正文内容</p></div></body></html>"
)


def test_body_missing_raises_distinguishable_error():
    with pytest.raises(ArticleBodyMissingError) as excinfo:
        WechatArticleParser().parse_and_validate(BODY_LESS_HTML, fallback_link="")
    # 消息文案保持不变；异常类型让调用方区分"跳过"与"失败"。
    assert "不包含有效微信文章正文" in str(excinfo.value)
    assert isinstance(excinfo.value, ArticleParseError)


def test_missing_fields_stays_plain_parse_error():
    with pytest.raises(ArticleParseError) as excinfo:
        WechatArticleParser().parse_and_validate(
            BODY_WITHOUT_FIELDS_HTML, fallback_link=""
        )
    assert not isinstance(excinfo.value, ArticleBodyMissingError)
    assert "缺少必要字段" in str(excinfo.value)


def test_text_share_page_with_title_and_time_counts_as_body():
    share_html = (
        "<html><script>window.real_item_show_type = '10';</script>"
        "<script>window.msg_title = '分享标题';</script>"
        "<script>var publish_time = '2026-12-01 08:00';</script>"
        "<body>分享内容</body></html>"
    )
    assert _has_valid_article_body(share_html) is True
    assert _has_valid_article_body(BODY_LESS_HTML) is False