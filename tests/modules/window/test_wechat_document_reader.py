"""wechat_document_reader 文档收集与活动文档选择测试。

bjwrsa 2026-12-20 复测实证：复用旧搜一搜窗口时行点击在 UIA 树尾部追加
新 webview，新旧 DocumentControl 并存；IsOffscreen/HasKeyboardFocus/
LegacyIAccessible 状态全部相同无法区分，只有树序 + 几何能定位活动标签
（Win32 z 序实测：树序最后的 document 宿主 HWND 位于最顶 0/3）。
"""
from src.modules.window.wechat_document_reader import (
    find_wechat_document_control,
    list_wechat_document_controls,
    select_active_wechat_document,
)


class FakeControl:
    def __init__(
        self,
        control_type: str,
        name: str = "",
        rect: tuple = (0, 0, 0, 0),
        children: list | None = None,
    ):
        self.ControlTypeName = control_type
        self.Name = name
        self.BoundingRectangle = rect
        self._children = list(children or [])

    def GetChildren(self) -> list:
        return list(self._children)


DOCUMENT_RECT = (1314, 506, 2258, 1090)
STALE_RECT = (1314, 458, 2258, 1042)


def _document(name: str, rect: tuple = DOCUMENT_RECT, children: list | None = None):
    return FakeControl("DocumentControl", name, rect, children)


def _root(*children) -> FakeControl:
    return FakeControl("PaneControl", "", (1306, 458, 2266, 1098), list(children))


def test_list_collects_documents_in_discovery_order():
    stale = _document("旧 - 搜一搜", STALE_RECT)
    current = _document("新 - 搜一搜")
    documents = list_wechat_document_controls(_root(stale, current))
    assert documents == [stale, current]


def test_list_prunes_document_subtrees():
    # 剪枝设计：网页内容子树不再下钻（标签级 document 均在 chrome 层），
    # document 内部嵌套的控件/文档不参与收集，遍历保持 chrome 层开销。
    content = FakeControl("TextControl", "文章", (1400, 600, 1500, 620))
    nested = _document("内嵌", DOCUMENT_RECT, [content])
    document = _document("主页", DOCUMENT_RECT, [nested])
    documents = list_wechat_document_controls(_root(document))
    assert [d.Name for d in documents] == ["主页"]


def test_select_active_prefers_last_valid_rect_document():
    stale = _document("旧 - 搜一搜", STALE_RECT)
    current = _document("新 - 搜一搜")
    # 树序最后的有效 rect document = 活动标签（Win32 z 序实测最顶）。
    assert select_active_wechat_document([stale, current]) is current
    assert select_active_wechat_document([current, stale]) is stale


def test_select_active_skips_zero_rect_documents():
    unrendered = _document("未渲染", (0, 0, 0, 0))
    rendered = _document("已渲染")
    assert select_active_wechat_document([unrendered, rendered]) is rendered
    # 末位无有效 rect 时退回上一个有效者，而不是返回未渲染文档。
    assert select_active_wechat_document([rendered, unrendered]) is rendered


def test_select_active_falls_back_to_first_when_all_invalid():
    first = _document("一", (0, 0, 0, 0))
    second = _document("二", (0, 0, 0, 0))
    assert select_active_wechat_document([first, second]) is first
    assert select_active_wechat_document([]) is None


def test_find_wechat_document_control_returns_active_among_multiple():
    stale = _document("旧 - 搜一搜", STALE_RECT)
    current = _document("新 - 搜一搜")
    root = _root(stale, current)
    assert find_wechat_document_control(root) is current


def test_find_wechat_document_control_single_document_unchanged():
    # 单 document 窗口（干净窗口）行为与旧版一致：直接返回。
    document = _document("主页")
    assert find_wechat_document_control(_root(document)) is document


def test_find_wechat_document_control_none_when_absent():
    assert find_wechat_document_control(FakeControl("PaneControl")) is None
    assert find_wechat_document_control(None) is None