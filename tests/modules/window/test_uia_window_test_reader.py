"""UiaWindowTestReader 日期组解析测试（Windows）。

直播验证钉死的两种卡片结构（transcript 2026-12-19 记录）：
- 独立主页窗口：日期组卡片是 GroupControl；
- 搜一搜原页内主页：日期组卡片是 ButtonControl，Name 聚合「标题 阅读 N 赞 N」，
  子树内含精确标题 TextControl + 阅读/赞指标 TextControl（指标被
  is_uia_metric_text 排除，标题取子树 TextControl）。
放宽只接受两种卡片类型；ImageControl 等同级节点不得被误判为日期组（过宽守卫）。
"""
from __future__ import annotations

import re

import pytest

from src.modules.window import uia_window_test_reader as reader_module
from src.modules.window.uia_article_group_parser import normalize_uia_text
from src.modules.window.uia_window_test_reader import UiaWindowTestReader
from src.modules.window.window_models import WindowInfo

ACCOUNT_NAME = "走进老河口统战"
TITLE1 = "《团结报》刊发《湖北襄阳老河口市：探索网络统战赋能县域发展新路径》"
TITLE2 = "老河口：网络统战赋能县域治理纪实"
# 快照节点名称经过 normalize_uia_text（NFKC），全角冒号会转为半角。
TITLE1_NORM = normalize_uia_text(TITLE1)
TITLE2_NORM = normalize_uia_text(TITLE2)

WINDOW_RECT = (1300, 450, 2270, 1100)
DOCUMENT_RECT = (1314, 506, 2258, 1090)


class FakeControl:
    """最小 UIA 控件替身：类型/名称/矩形/父子与兄弟链/运行时 ID。"""

    def __init__(self, control_type: str, name: str = "", rect: tuple = (0, 0, 0, 0)):
        self.ControlTypeName = control_type
        self.Name = name
        self.BoundingRectangle = rect
        self.IsOffscreen = False
        self._children: list["FakeControl"] = []
        self._parent: "FakeControl | None" = None

    def add(self, *children: "FakeControl") -> "FakeControl":
        for child in children:
            child._parent = self
            self._children.append(child)
        return self

    def GetChildren(self) -> list["FakeControl"]:
        return list(self._children)

    def GetRuntimeId(self) -> tuple:
        return ()

    def GetFirstChildControl(self):
        return self._children[0] if self._children else None

    def GetLastChildControl(self):
        return self._children[-1] if self._children else None

    def GetNextSiblingControl(self):
        if self._parent is None:
            return None
        siblings = self._parent._children
        index = siblings.index(self)
        return siblings[index + 1] if index + 1 < len(siblings) else None

    def GetPreviousSiblingControl(self):
        if self._parent is None:
            return None
        siblings = self._parent._children
        index = siblings.index(self)
        return siblings[index - 1] if index > 0 else None


class FakeHomeTree:
    """公众号主页 UIA 树：document → body → 日期组列表（末尾加载提示）。

    日期组结构 = [日期行 GroupControl(内含日期 TextControl), 卡片]；
    卡片子树 = 封面 GroupControl + 文本区 GroupControl(标题 TextControl +
    指标 GroupControl(指标 TextControl))。
    """

    def __init__(self, *, card_type: str):
        self.title_nodes: list[FakeControl] = []
        self.root = FakeControl("PaneControl", "", WINDOW_RECT)
        self.document = FakeControl("DocumentControl", ACCOUNT_NAME, DOCUMENT_RECT)
        self.body = FakeControl("GroupControl", "", DOCUMENT_RECT)
        self.date_list = FakeControl("GroupControl", "", (1566, 796, 2006, 1080))
        self.root.add(self.document)
        self.document.add(self.body)
        self.body.add(self.date_list)

        self.date_list.add(
            self._date_group(
                group_rect=(1590, 796, 1982, 960),
                date_row_rect=(1590, 796, 1982, 833),
                date_text="星期五",
                date_rect=(1606, 808, 1642, 824),
                card_type=card_type,
                card_rect=(1590, 833, 1982, 960),
                title=TITLE1,
                title_rect=(1740, 850, 1966, 890),
                metrics_rect=(1740, 900, 1966, 940),
                metric_text="阅读 3 赞 1",
            ),
            self._date_group(
                group_rect=(1590, 960, 1982, 1120),
                date_row_rect=(1590, 960, 1982, 997),
                date_text="星期四",
                date_rect=(1606, 972, 1642, 988),
                card_type=card_type,
                card_rect=(1590, 997, 1982, 1120),
                title=TITLE2,
                title_rect=(1740, 1014, 1966, 1054),
                metrics_rect=(1740, 1064, 1966, 1104),
                metric_text="阅读 12 赞 66",
            ),
            FakeControl("TextControl", "正在加载...", (1752, 1050, 1820, 1068)),
        )

    def _date_group(self, **kwargs) -> FakeControl:
        group = FakeControl("GroupControl", "", kwargs["group_rect"])
        date_row = FakeControl("GroupControl", "", kwargs["date_row_rect"])
        date_row.add(
            FakeControl("TextControl", kwargs["date_text"], kwargs["date_rect"])
        )
        group.add(date_row)
        self.title_nodes.append(
            self._card(
                group,
                card_type=kwargs["card_type"],
                card_rect=kwargs["card_rect"],
                title=kwargs["title"],
                title_rect=kwargs["title_rect"],
                metrics_rect=kwargs["metrics_rect"],
                metric_text=kwargs["metric_text"],
            )
        )
        return group

    def _card(self, group, *, card_type, card_rect, title, title_rect, metrics_rect, metric_text):
        # 原页内 ButtonControl 的 Name 聚合标题与指标；独立主页 GroupControl 无名。
        name = f"{title} {metric_text}" if card_type == "ButtonControl" else ""
        card = FakeControl(card_type, name, card_rect)
        left, top, right, bottom = card_rect
        cover = FakeControl(
            "GroupControl", "", (left + 16, top + 12, left + 136, bottom - 12)
        )
        text_area = FakeControl(
            "GroupControl", "", (left + 150, top + 12, right - 16, bottom - 12)
        )
        title_node = FakeControl("TextControl", title, title_rect)
        metrics = FakeControl("GroupControl", "", metrics_rect)
        metrics.add(
            FakeControl(
                "TextControl",
                metric_text,
                (metrics_rect[0], metrics_rect[1] + 5, metrics_rect[0] + 110, metrics_rect[3] - 5),
            )
        )
        text_area.add(title_node, metrics)
        card.add(cover, text_area)
        group.add(card)
        return title_node


def make_window(root) -> WindowInfo:
    return WindowInfo(
        handle=300,
        title="微信",
        class_name="Chrome_WidgetWin_0",
        process_name="WeChatAppEx.exe",
        rect=WINDOW_RECT,
        control=root,
    )


@pytest.mark.parametrize("card_type", ["ButtonControl", "GroupControl"])
def test_read_extracts_date_groups_and_cards(card_type):
    tree = FakeHomeTree(card_type=card_type)
    snapshot = UiaWindowTestReader().read(make_window(tree.root))

    assert [group.date_text for group in snapshot.groups] == ["星期五", "星期四"]
    assert snapshot.loading is True
    assert len(snapshot.all_cards) == 2

    first, second = snapshot.all_cards
    assert first.title == TITLE1_NORM
    assert first.raw_title == TITLE1_NORM
    assert first.date_text == "星期五"
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", first.published_date)
    # 卡片完全在视口内 → 点击点 = 卡片中心。
    assert first.click_point == ((1590 + 1982) // 2, (833 + 960) // 2)
    assert second.title == TITLE2_NORM
    # 第二张卡片被视口下边界裁切 → 点击点 = 可见部分中心。
    assert second.visible_rect == (1590, 997, 1982, 1090)
    assert second.click_point == (1786, (997 + 1090) // 2)
    assert len(snapshot.visible_cards) == 2
    assert not any(card.is_more_trigger for card in snapshot.all_cards)


def test_read_date_groups_returns_headers_only():
    tree = FakeHomeTree(card_type="ButtonControl")
    snapshot = UiaWindowTestReader().read_date_groups(make_window(tree.root))

    assert [group.date_text for group in snapshot.groups] == ["星期五", "星期四"]
    assert len(snapshot.visible_groups) == 2
    assert snapshot.loading is True
    assert snapshot.content_viewport == DOCUMENT_RECT


def test_cached_date_list_reused_and_titles_refreshed(monkeypatch):
    tree = FakeHomeTree(card_type="ButtonControl")
    window = make_window(tree.root)
    reader = UiaWindowTestReader()
    assert reader.read(window).all_cards[0].title == TITLE1_NORM

    def _boom(*args, **kwargs):
        raise AssertionError("第二次读取不应重新定位日期组列表")

    monkeypatch.setattr(reader_module, "_find_date_group_list", _boom)
    tree.title_nodes[0].Name = "新标题文章"
    second = reader.read(window)
    assert second.all_cards[0].title == "新标题文章"
    assert len(second.groups) == 2


def test_image_card_blocks_date_group_detection():
    # 过宽守卫：卡片位置换成 ImageControl 时不得被当作日期组解析。
    tree = FakeHomeTree(card_type="ImageControl")
    with pytest.raises(RuntimeError, match="公众号主页没有找到日期组列表"):
        UiaWindowTestReader().read(make_window(tree.root))