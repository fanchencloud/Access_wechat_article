"""Linux AT-SPI readers：卡片/主页/文档读取，夹具取自 V9 dump 结构。"""
from __future__ import annotations

from typing import Any

import pytest

from src.modules.window.atspi_article_card_reader import (
    AtspiArticleCardReader,
    parse_card_tree,
)
from src.modules.window.atspi_document_reader import AtspiDocumentReader
from src.modules.window.atspi_home_reader import AtspiHomeReader
from src.modules.window.linux_home_window_finder import LinuxHomeWindow

FAKE_WINDOW = LinuxHomeWindow(
    xid="0x180003a",
    title="公众号",
    pid=222,
    rect=(660, 156, 600, 800),
    frame_name="公众号",
)

_METRIC_188 = "阅读 188  赞 10  "
_METRIC_2163 = "阅读 2163  赞 15  "
_METRIC_246 = "阅读 246  赞 6  "


def _node(role: str, name: str, rect: tuple = (), text: str = "", children: list | None = None) -> dict:
    return {
        "role": role,
        "name": name,
        "text": text,
        "rect": list(rect),
        "actions": [],
        "children": children or [],
    }


def _date_group(date_text: str, card_name: str, rect_y: int) -> dict:
    return _node(
        "section", "", (784, rect_y, 352, 249),
        children=[
            _node(
                "paragraph", "", (784, rect_y, 352, 33), text=date_text,
                children=[_node("static", date_text)],
            ),
            _node("button", card_name, (784, rect_y + 32, 352, 217)),
        ],
    )


V9_TREE = _node(
    "frame", "公众号", (660, 156, 600, 800),
    children=[
        _node(
            "panel", "",
            children=[
                _node(
                    "document web", "公众号",
                    children=[
                        _node(
                            "section", "",
                            children=[
                                _node(
                                    "section", "￼走进老河口统战￼￼",
                                    children=[
                                        _node(
                                            "section", "￼",
                                            children=[
                                                _node("section", "走进老河口统战"),
                                            ],
                                        ),
                                        _node("static", "中共老河口市委统一战线工作部"),
                                    ],
                                ),
                                _node(
                                    "paragraph", "11篇原创内容",
                                    children=[_node("static", "11篇原创内容")],
                                ),
                            ],
                        ),
                        _node(
                            "section", "",
                            children=[
                                _node(
                                    "section", "",
                                    children=[
                                        _date_group("星期五", f"《团结报》刊发《湖北襄阳老河口市：探索网络统战赋能县域发展新路径》 {_METRIC_188}", 435),
                                        _date_group("星期四", f"老河口市委统战部召开统战工作座谈会 {_METRIC_2163}", 697),
                                        _date_group("12月12日", f"弦歌汇雅韵\xa0同心启新程——我市举办各界人士迎新春音乐会 {_METRIC_246}", 959),
                                    ],
                                ),
                                _node("static", "正在加载..."),
                            ],
                        ),
                    ],
                ),
            ],
        ),
    ],
)

EMPTY_TREE = _node("frame", "公众号")


class FakeBridge:
    def __init__(self, tree: dict = V9_TREE, document_title: str = "") -> None:
        self.tree = tree
        self.document_title = document_title
        self.calls: list[tuple[str, Any]] = []

    def __call__(self, op: str, args: Any = None, timeout: float = 15.0) -> Any:
        self.calls.append((op, args))
        if op == "dump-tree":
            return self.tree
        if op == "document-title":
            return {"title": self.document_title}
        raise AssertionError(f"未预期的 op: {op}")


def test_card_reader_extracts_title_and_metrics() -> None:
    reader = AtspiArticleCardReader(bridge=FakeBridge())
    targets = reader.read(FAKE_WINDOW, account_name="走进老河口统战")
    assert len(targets) == 3  # 三个日期组各一张卡片
    second = targets[1]
    assert second.title == "老河口市委统战部召开统战工作座谈会"
    assert second.metric_text == "阅读 2163 赞 15"
    assert second.date_text == "星期四"
    assert second.account_name == "走进老河口统战"
    # 点击坐标 = 卡片 rect 中心
    assert (second.click_x, second.click_y) == (784 + 352 // 2, 697 + 32 + 217 // 2)
    cards = parse_card_tree(V9_TREE)
    assert cards[0].read_count == 188 and cards[0].like_count == 10
    assert cards[1].read_count == 2163 and cards[1].like_count == 15


def test_card_reader_groups_by_date() -> None:
    cards = parse_card_tree(V9_TREE)
    assert [card.date_text for card in cards] == ["星期五", "星期四", "12月12日"]
    reader = AtspiArticleCardReader(bridge=FakeBridge())
    targets = reader.read(FAKE_WINDOW)
    assert targets[2].date_text == "12月12日"
    assert targets[2].published_date.endswith("-12-12")


def test_card_reader_date_from_static_child_when_paragraph_self_empty() -> None:
    """真实 Linux 树：日期段落自身 text/name 为空，日期在其 static 子节点。"""

    tree = _node(
        "frame", "公众号", (660, 156, 600, 800),
        children=[
            _node(
                "section", "",
                children=[
                    _node(
                        "section", "",
                        children=[
                            _node(
                                "section", "",
                                children=[
                                    _node(
                                        "section", "",
                                        children=[
                                            _node(
                                                "paragraph", "", (784, 435, 352, 33),
                                                children=[_node("static", "星期五")],
                                            ),
                                            _node(
                                                "button",
                                                f"《团结报》刊发文章 {_METRIC_188}",
                                                (784, 467, 352, 217),
                                            ),
                                        ],
                                    ),
                                ],
                            ),
                        ],
                    ),
                ],
            ),
        ],
    )
    cards = parse_card_tree(tree)
    assert len(cards) == 1
    assert cards[0].date_text == "星期五"


def test_card_reader_targets_convert_native_rect_to_ltrb() -> None:
    """AT-SPI 原生 (x,y,w,h) → 项目标准 (left,top,right,bottom)。

    home_scan_service._valid_rect 按 ltrb 校验（right>left 且 bottom>top）；
    原生格式直传时屏幕 x 坐标远大于宽，全部矩形被判无效（2026-12-20 E2E
    实证：29 条 INCLUDE 候选全被 _to_home_target 跳过）。
    """
    reader = AtspiArticleCardReader(bridge=FakeBridge())
    targets = reader.read(FAKE_WINDOW, account_name="走进老河口统战")
    second = targets[1]  # button rect (784, 729, 352, 217)；日期段落 (784, 697, 352, 33)
    assert second.title_rect == (784, 729, 784 + 352, 729 + 217)
    assert second.metric_rect == (784, 729, 1136, 946)
    assert second.date_rect == (784, 697, 1136, 730)
    # 点击坐标仍按原生 (x,y,w,h) 取中心，不受转换影响
    assert (second.click_x, second.click_y) == (784 + 352 // 2, 729 + 217 // 2)


def test_linux_targets_pass_home_scan_rect_gate() -> None:
    """E2E 回归锁：Linux 卡片 target 必须能通过 home_scan 的 rect 门禁。"""
    from src.services.main_flow.home_scan_service import HomeScanService

    reader = AtspiArticleCardReader(bridge=FakeBridge())
    targets = reader.read(FAKE_WINDOW, account_name="走进老河口统战")
    assert targets
    for index, target in enumerate(targets):
        result = HomeScanService._to_home_target(
            target,
            account_name="走进老河口统战",
            snapshot_id="snap-1",
            sequence=index + 1,
        )
        assert result is not None, f"卡片 {index}（{target.title}）被 _to_home_target 拒绝"


def test_card_reader_empty_tree_raises_reopen_guidance() -> None:
    reader = AtspiArticleCardReader(bridge=FakeBridge(tree=EMPTY_TREE))
    with pytest.raises(RuntimeError, match="重新打开"):
        reader.read(FAKE_WINDOW)


def test_card_reader_viewport_loading_flag() -> None:
    reader = AtspiArticleCardReader(bridge=FakeBridge())
    observation = reader.read_viewport(FAKE_WINDOW, account_name="走进老河口统战")
    assert observation.loading is True
    assert len(observation.targets) == 3


def test_home_reader_extracts_account_name() -> None:
    info = AtspiHomeReader(bridge=FakeBridge()).read(FAKE_WINDOW)
    assert info.account_name == "走进老河口统战"


def test_document_reader_returns_title() -> None:
    reader = AtspiDocumentReader(
        bridge=FakeBridge(document_title="老河口市委统战部召开统战工作座谈会")
    )
    assert reader.read_title(FAKE_WINDOW) == "老河口市委统战部召开统战工作座谈会"