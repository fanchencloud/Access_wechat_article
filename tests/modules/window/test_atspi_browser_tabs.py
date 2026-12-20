"""Task 10：Linux 标签层（reload 钩子 + 关闭时序）与窗口测试 reader。

关闭时序按 spec §5.1 步骤序列边界决定：close 内部先 press「重新加载」
（C4：强制主文档走真实网络供 MITM 捕获）→ 轮询 document-title 变化
（重渲染信号，超时= document_return_timeout_seconds，超时仍继续关闭，
对齐 close_as_capture_deadline 语义）→ 按 V7 定位 close 按钮 press
（非活动标签先激活 page tab）→ do_action 返回 True 即确认（V7）。
适配器不触碰捕获层（决策记录 #3）。
"""
from __future__ import annotations

import logging
from typing import Any

import pytest

from src.modules.window.atspi_browser_tabs import AtspiWechatBrowserTabAdapter
from src.modules.window.atspi_window_test_reader import AtspiWindowTestReader
from src.modules.window.linux_home_window_finder import LinuxHomeWindow
from src.modules.window.uia_window_test_reader import (
    UiaWindowTestDateSnapshot,
    UiaWindowTestSnapshot,
)
from src.modules.window.window_models import BrowserTabInfo


FAKE_WINDOW = LinuxHomeWindow(
    xid="0x180003a",
    title="公众号",
    pid=222,
    rect=(660, 156, 600, 800),
    frame_name="公众号",
)

ARTICLE_FRAME = "深度解读：Linux 支持"

ACTIVE_TAB = BrowserTabInfo(
    tab_id=f"frame:{ARTICLE_FRAME}#0",
    owner_handle=0,
    title=ARTICLE_FRAME,
    rect=(0, 0, 900, 700),
    is_active=True,
    control={"frame": ARTICLE_FRAME, "tab_index": 0},
)

INACTIVE_TAB = BrowserTabInfo(
    tab_id=f"frame:{ARTICLE_FRAME}#1",
    owner_handle=0,
    title="另一篇文章标题",
    rect=(0, 0, 900, 700),
    is_active=False,
    control={"frame": ARTICLE_FRAME, "tab_index": 1},
)


def _node(role: str, name: str, rect: tuple = (), text: str = "", children: list | None = None) -> dict:
    return {
        "role": role,
        "name": name,
        "text": text,
        "rect": list(rect),
        "actions": [],
        "children": children or [],
    }


# V7：标签条在文章窗口标题栏区 page tab list → panel → page tab；
# close 按钮（button name='关闭'）仅活动标签有；工具栏含重新加载/后退/前进。
ARTICLE_TAB_TREE = _node(
    "frame", ARTICLE_FRAME, (0, 0, 900, 700),
    children=[
        _node(
            "panel", "",
            children=[
                _node(
                    "page tab list", "",
                    children=[
                        _node(
                            "panel", "",
                            children=[
                                _node(
                                    "page tab", ARTICLE_FRAME,
                                    children=[_node("button", "关闭")],
                                ),
                                _node("page tab", "另一篇文章标题"),
                            ],
                        ),
                    ],
                ),
                _node("button", "重新加载"),
                _node("button", "后退"),
                _node("button", "前进"),
            ],
        ),
        _node("document web", ARTICLE_FRAME),
    ],
)

APP_LIST = [
    {
        "name": "WeChatAppEx",
        "frames": [
            {"name": "公众号", "document_title": "公众号"},
            {"name": ARTICLE_FRAME, "document_title": ARTICLE_FRAME},
        ],
    }
]


class FakeBridge:
    """按 op 分发；press/document-title 支持按调用序弹出结果。"""

    def __init__(
        self,
        *,
        app_list: list | None = None,
        exists_found: bool = True,
        press_results: list[dict] | None = None,
        title_queue: list[str] | None = None,
        dump_trees: dict | None = None,
    ) -> None:
        self.calls: list[tuple[str, dict]] = []
        self._app_list = app_list if app_list is not None else APP_LIST
        self._exists_found = exists_found
        self._press_results = list(press_results or [])
        self._title_queue = list(title_queue or [])
        self._last_title = self._title_queue[-1] if self._title_queue else ""
        self._dump_trees = dump_trees

    def __call__(self, op: str, args: dict | None = None, **kwargs) -> Any:
        self.calls.append((op, dict(args or {})))
        if op == "press":
            if self._press_results:
                return dict(self._press_results.pop(0))
            return {"pressed": True, "matched": "x"}
        if op == "exists":
            return {"found": self._exists_found}
        if op == "document-title":
            if self._title_queue:
                self._last_title = self._title_queue.pop(0)
            return {"title": self._last_title}
        if op == "dump-tree":
            if self._dump_trees is not None:
                return self._dump_trees
            return ARTICLE_TAB_TREE
        if op == "app-list":
            return self._app_list
        raise AssertionError(f"未预期的 bridge op：{op}")

    @property
    def press_args(self) -> list[dict]:
        return [args for op, args in self.calls if op == "press"]

    def call_index(self, op: str, contains: str = "") -> int:
        for index, (called_op, args) in enumerate(self.calls):
            if called_op == op and contains in str(args.get("name_contains", "")):
                return index
        raise AssertionError(f"未找到调用：{op} contains={contains!r}")


class FakeClock:
    def __init__(self, step: float = 0.03) -> None:
        self.now = 0.0
        self.step = step

    def __call__(self) -> float:
        self.now += self.step
        return self.now


def make_adapter(bridge: FakeBridge, *, timeout: float = 2.0, clock: Any = None) -> AtspiWechatBrowserTabAdapter:
    return AtspiWechatBrowserTabAdapter(
        document_return_timeout_seconds=timeout,
        bridge=bridge,
        monotonic=clock if clock is not None else FakeClock(),
        sleep=lambda _seconds: None,
    )


def test_close_triggers_reload_before_closing_tab():
    bridge = FakeBridge(
        press_results=[
            {"pressed": True, "matched": "重新加载"},
            {"pressed": True, "matched": "关闭"},
        ],
        title_queue=["旧标题", "旧标题", "新标题"],
    )
    adapter = make_adapter(bridge)

    adapter.close_tab(ACTIVE_TAB, home_window_handle=0x180003a)

    # press「重新加载」先于 press 标签 close。
    reload_idx = bridge.call_index("press", "重新加载")
    close_idx = bridge.call_index("press", "关闭")
    assert reload_idx < close_idx
    # 中间有重渲染等待轮询（baseline 在 reload 前，变化检测在 reload 后）。
    title_indexes = [i for i, (op, _) in enumerate(bridge.calls) if op == "document-title"]
    assert title_indexes, "应有 document-title 轮询"
    assert any(reload_idx < i < close_idx for i in title_indexes)
    # reload press 用 button + 名称匹配。
    assert bridge.press_args[0] == {
        "frame": ARTICLE_FRAME,
        "role": "button",
        "name_contains": "重新加载",
    }


def test_close_times_out_then_still_closes():
    # document-title 一直不变 → 超时后仍执行关标签（不 raise）。
    bridge = FakeBridge(
        press_results=[
            {"pressed": True, "matched": "重新加载"},
            {"pressed": True, "matched": "关闭"},
        ],
        title_queue=["旧标题"],
    )
    adapter = make_adapter(bridge, timeout=0.05, clock=FakeClock(step=0.03))

    adapter.close_tab(ACTIVE_TAB, home_window_handle=0x180003a)

    assert bridge.call_index("press", "关闭") > bridge.call_index("press", "重新加载")


def test_close_without_reload_button_degrades_gracefully(caplog):
    # Review Focus #5：找不到「重新加载」→ 跳过 reload 直接关闭，写诊断记录。
    bridge = FakeBridge(exists_found=False)
    adapter = make_adapter(bridge)

    with caplog.at_level(logging.WARNING):
        adapter.close_tab(ACTIVE_TAB, home_window_handle=0x180003a)

    assert all("重新加载" not in args.get("name_contains", "") for args in bridge.press_args)
    assert bridge.call_index("press", "关闭") >= 0
    assert "重新加载" in caplog.text


def test_close_inactive_tab_activates_page_tab_first():
    # V7：close 按钮仅活动标签有 → 关非活动标签先 press 其 page tab 激活。
    bridge = FakeBridge(
        press_results=[
            {"pressed": True, "matched": "重新加载"},
            {"pressed": True, "matched": "另一篇文章标题"},
            {"pressed": True, "matched": "关闭"},
        ],
        title_queue=["旧标题", "新标题"],
    )
    adapter = make_adapter(bridge)

    adapter.close_tab(INACTIVE_TAB, home_window_handle=0x180003a)

    activate_idx = bridge.call_index("press", "另一篇文章标题")
    close_idx = bridge.call_index("press", "关闭")
    assert activate_idx < close_idx
    activate_call = bridge.calls[activate_idx]
    assert activate_call[1]["role"] == "page tab"


def test_close_rejects_home_page_title():
    bridge = FakeBridge()
    adapter = make_adapter(bridge)
    home_tab = BrowserTabInfo(
        tab_id="frame:公众号",
        owner_handle=0,
        title="公众号",
        rect=(0, 0, 600, 800),
        is_active=True,
        control={"frame": "公众号"},
    )

    with pytest.raises(RuntimeError):
        adapter.close_tab(home_tab, home_window_handle=0x180003a)

    assert bridge.press_args == []


def test_close_raises_when_close_press_missed():
    bridge = FakeBridge(
        press_results=[
            {"pressed": True, "matched": "重新加载"},
            {"pressed": False, "matched": None},
        ],
        title_queue=["旧标题", "新标题"],
    )
    adapter = make_adapter(bridge)

    with pytest.raises(RuntimeError):
        adapter.close_tab(ACTIVE_TAB, home_window_handle=0x180003a)


def test_list_tabs_maps_page_tabs_and_skips_home_frame():
    bridge = FakeBridge()
    adapter = make_adapter(bridge)

    tabs = adapter.list_tabs()

    titles = [tab.title for tab in tabs]
    assert titles == [ARTICLE_FRAME, "另一篇文章标题"]
    assert [tab.is_active for tab in tabs] == [True, False]
    assert tabs[0].tab_id == f"frame:{ARTICLE_FRAME}#0"
    # 主页 frame 不产出标签。
    assert all(tab.title != "公众号" for tab in tabs)


def test_active_tab_returns_the_one_with_close_button():
    bridge = FakeBridge()
    adapter = make_adapter(bridge)

    active = adapter.active_tab()

    assert active is not None
    assert active.title == ARTICLE_FRAME
    assert active.is_active is True


def test_active_tab_returns_none_without_active_tab():
    bridge = FakeBridge(
        dump_trees=_node(
            "frame", ARTICLE_FRAME,
            children=[
                _node(
                    "page tab list", "",
                    children=[
                        _node("panel", "", children=[
                            _node("page tab", ARTICLE_FRAME),
                            _node("page tab", "另一篇文章标题"),
                        ]),
                    ],
                ),
            ],
        ),
    )
    adapter = make_adapter(bridge)

    assert adapter.active_tab() is None


# ---------- AtspiWindowTestReader ----------

_METRIC_188 = "阅读 188 赞 10 "
_METRIC_2163 = "阅读 2163 赞 15 "
_METRIC_246 = "阅读 246 赞 6 "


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


READER_TREE = _node(
    "document web", "公众号",
    children=[
        _date_group(
            "星期五",
            f"《团结报》刊发《湖北襄阳老河口市：探索网络统战赋能县域发展新路径》 {_METRIC_188}",
            435,
        ),
        _date_group(
            "星期四",
            f"老河口市委统战部召开统战工作座谈会 {_METRIC_2163}",
            697,
        ),
        _date_group(
            "12月13日",
            f"老河口市委统战部理论学习中心组分专题开展集中学习 {_METRIC_246}",
            959,
        ),
        _node("static", "正在加载"),
    ],
)


def make_reader(bridge: FakeBridge | None = None) -> AtspiWindowTestReader:
    if bridge is None:
        bridge = FakeBridge(dump_trees=READER_TREE)
    return AtspiWindowTestReader(bridge=bridge)


def test_reader_read_builds_snapshot_from_dump_tree():
    reader = make_reader()

    snapshot = reader.read(FAKE_WINDOW)

    assert isinstance(snapshot, UiaWindowTestSnapshot)
    assert len(snapshot.all_cards) == 3
    assert len(snapshot.visible_cards) == 3
    assert len(snapshot.groups) == 3
    assert [group.date_text for group in snapshot.groups] == ["星期五", "星期四", "12月13日"]
    assert snapshot.content_viewport == FAKE_WINDOW.rect
    assert snapshot.node_count > 0
    assert snapshot.loading is True
    first = snapshot.all_cards[0]
    assert "阅读" not in first.title
    assert first.date_text == "星期五"
    assert first.click_point is not None
    assert first.is_more_trigger is False


def test_reader_read_date_groups_returns_headers():
    reader = make_reader()

    snapshot = reader.read_date_groups(FAKE_WINDOW)

    assert isinstance(snapshot, UiaWindowTestDateSnapshot)
    assert len(snapshot.groups) == 3
    assert [group.date_text for group in snapshot.groups] == ["星期五", "星期四", "12月13日"]
    assert snapshot.groups[0].runtime_id == ()
    assert snapshot.visible_groups == snapshot.groups
    assert snapshot.loading is True


def test_reader_empty_tree_degrades_to_empty_snapshot():
    reader = make_reader(FakeBridge(dump_trees=_node("frame", "公众号")))

    snapshot = reader.read(FAKE_WINDOW)

    assert snapshot.all_cards == ()
    assert snapshot.groups == ()