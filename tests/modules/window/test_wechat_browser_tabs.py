"""UiaWechatBrowserTabAdapter.close_tab 原页内恢复测试（Windows 搜一搜流程）。

直播验证钉死的路径：搜一搜原页内主页与文章页同属一个 document 标签，
Ctrl+W 无效；恢复主页的唯一有效原语是 PostMessage 点击文章页顶部的
公众号名称节点（ButtonControl，rect (1439,601,1549,621) → 中心 (1494,611)）。
判别式：restore_account_name 非空 + tab_id 以 document: 开头 + 所属窗口
就是主页窗口；不命中或名称节点缺失时严格回退原 Ctrl+W 路径。
"""
from __future__ import annotations

import pytest

from src.modules.window import wechat_browser_tabs as tabs_module
from src.modules.window.wechat_browser_tabs import (
    UiaWechatBrowserTabAdapter,
    WechatBrowserTabService,
)
from src.modules.window.window_models import BrowserTabInfo, WindowInfo

ACCOUNT_NAME = "走进老河口统战"
ARTICLE_TITLE = "文章标题"
HOME_HANDLE = 300
DETAIL_HANDLE = 400
NAME_NODE_RECT = (1439, 601, 1549, 621)
NAME_NODE_CENTER = (1494, 611)
HOME_WINDOW_RECT = (1306, 458, 2266, 1098)


class FakeClock:
    def __init__(self, step: float = 2.0):
        self._t = 0.0
        self._step = step

    def monotonic(self) -> float:
        self._t += self._step
        return self._t

    def sleep(self, _seconds: float) -> None:
        return None


class FakeControl:
    """最小 UIA 控件替身：类型/名称/矩形/子节点。"""

    def __init__(self, control_type: str, name: str = "", rect: tuple = (0, 0, 0, 0)):
        self.ControlTypeName = control_type
        self.Name = name
        self.BoundingRectangle = rect
        self._children: list["FakeControl"] = []

    def add(self, *children: "FakeControl") -> "FakeControl":
        self._children.extend(children)
        return self

    def GetChildren(self) -> list["FakeControl"]:
        return list(self._children)


def make_article_tree(*, with_name_node: bool = True):
    """文章页 UIA 树：名称栏（可选公众号名称 ButtonControl）+ document。"""
    document = FakeControl("DocumentControl", ARTICLE_TITLE, (1314, 506, 2258, 1090))
    root = FakeControl("PaneControl", "", HOME_WINDOW_RECT)
    name_bar = FakeControl("GroupControl", "", (1314, 590, 2258, 640))
    if with_name_node:
        name_bar.add(
            FakeControl("ButtonControl", ACCOUNT_NAME, NAME_NODE_RECT)
        )
    root.add(name_bar, document)
    return root, document


def make_window(handle: int, root) -> WindowInfo:
    return WindowInfo(
        handle=handle,
        title="微信",
        class_name="Chrome_WidgetWin_0",
        process_name="WeChatAppEx.exe",
        rect=HOME_WINDOW_RECT,
        control=root,
    )


def make_selected(*, tab_id: str = "document:300", owner_handle: int = HOME_HANDLE) -> BrowserTabInfo:
    return BrowserTabInfo(
        tab_id=tab_id,
        owner_handle=owner_handle,
        title=ARTICLE_TITLE,
        rect=NAME_NODE_RECT,
        is_active=True,
        control=None,
    )


class RecordingClicker:
    """记录调用；x/y 可选，兼作单参数的 Ctrl+W closer 记录器。"""

    def __init__(self, on_click=None):
        self.calls: list[tuple] = []
        self._on_click = on_click

    def __call__(self, handle: int, x: int | None = None, y: int | None = None) -> None:
        self.calls.append((handle, x, y) if y is not None else (handle,))
        if self._on_click is not None:
            self._on_click(handle) if y is None else self._on_click(handle, x, y)


def make_adapter(
    windows: list[WindowInfo],
    *,
    closer: RecordingClicker | None = None,
    clock: FakeClock | None = None,
) -> UiaWechatBrowserTabAdapter:
    clock = clock or FakeClock()
    return UiaWechatBrowserTabAdapter(
        enumerate_windows=lambda: list(windows),
        document_keyboard_closer=closer or RecordingClicker(),
        monotonic=clock.monotonic,
        sleep=clock.sleep,
    )


def test_in_place_restore_clicks_account_name_and_waits(monkeypatch):
    root, document = make_article_tree(with_name_node=True)
    window = make_window(HOME_HANDLE, root)

    def _click(handle: int, x: int, y: int) -> None:
        # 模拟原页内导航：点击名称后 document 标题变为主页账号名。
        document.Name = ACCOUNT_NAME

    clicker = RecordingClicker(on_click=_click)
    closer = RecordingClicker()
    monkeypatch.setattr(tabs_module, "_post_message_click", clicker)
    adapter = make_adapter([window], closer=closer)

    adapter.close_tab(
        make_selected(),
        home_window_handle=HOME_HANDLE,
        restore_account_name=ACCOUNT_NAME,
    )

    assert clicker.calls == [(HOME_HANDLE, *NAME_NODE_CENTER)]
    assert closer.calls == []  # 原页内恢复成功，不发 Ctrl+W。


def test_missing_name_node_falls_back_to_ctrl_w_and_times_out(monkeypatch):
    root, _document = make_article_tree(with_name_node=False)
    window = make_window(HOME_HANDLE, root)
    clicker = RecordingClicker()
    closer = RecordingClicker()
    monkeypatch.setattr(tabs_module, "_post_message_click", clicker)
    adapter = make_adapter([window], closer=closer)

    with pytest.raises(RuntimeError, match="文章页返回后标题未变化"):
        adapter.close_tab(
            make_selected(),
            home_window_handle=HOME_HANDLE,
            restore_account_name=ACCOUNT_NAME,
        )

    assert clicker.calls == []  # 名称节点缺失 → 不点击。
    assert closer.calls == [(HOME_HANDLE,)]  # 回退 Ctrl+W，标题等待超时。


def test_owner_window_differs_from_home_uses_ctrl_w(monkeypatch):
    # 判别式：文章标签所属窗口是独立详情窗口（400），不是主页窗口（300）。
    home_root, _ = make_article_tree(with_name_node=True)
    detail_root, _ = make_article_tree(with_name_node=True)
    home_window = make_window(HOME_HANDLE, home_root)
    detail_window = make_window(DETAIL_HANDLE, detail_root)
    clicker = RecordingClicker()
    closer = RecordingClicker()
    monkeypatch.setattr(tabs_module, "_post_message_click", clicker)
    adapter = make_adapter([home_window, detail_window], closer=closer)

    with pytest.raises(RuntimeError, match="文章页返回后标题未变化"):
        adapter.close_tab(
            make_selected(tab_id=f"document:{DETAIL_HANDLE}", owner_handle=DETAIL_HANDLE),
            home_window_handle=HOME_HANDLE,
            restore_account_name=ACCOUNT_NAME,
        )

    assert clicker.calls == []  # owner≠home → 不原页内点击。
    assert closer.calls == [(DETAIL_HANDLE,)]  # Ctrl+W 发给详情窗口。


def test_tabitem_style_hash_tab_id_uses_ctrl_w(monkeypatch):
    # 判别式：TabItem 标签页流程的 tab_id 是 sha256 哈希，不以 document: 开头。
    root, _ = make_article_tree(with_name_node=True)
    window = make_window(HOME_HANDLE, root)
    clicker = RecordingClicker()
    closer = RecordingClicker()
    monkeypatch.setattr(tabs_module, "_post_message_click", clicker)
    adapter = make_adapter([window], closer=closer)

    adapter.close_tab(
        make_selected(tab_id="a1b2c3d4e5f6a7b8c9d0"),
        home_window_handle=HOME_HANDLE,
        restore_account_name=ACCOUNT_NAME,
    )

    assert clicker.calls == []
    assert closer.calls == [(HOME_HANDLE,)]  # 哈希标签 → 原 Ctrl+W 路径，无标题等待。


def test_empty_restore_account_name_uses_ctrl_w(monkeypatch):
    root, document = make_article_tree(with_name_node=True)
    window = make_window(HOME_HANDLE, root)

    def _closer(handle: int) -> None:
        # 独立流程下 Ctrl+W 关闭文章页后 document 标题变化。
        document.Name = ACCOUNT_NAME

    clicker = RecordingClicker()
    closer = RecordingClicker(on_click=_closer)
    monkeypatch.setattr(tabs_module, "_post_message_click", clicker)
    adapter = make_adapter([window], closer=closer)

    adapter.close_tab(
        make_selected(),
        home_window_handle=HOME_HANDLE,
        restore_account_name="",
    )

    assert clicker.calls == []  # 空恢复名 → 即使 owner==home 也不原页内点击。
    assert closer.calls == [(HOME_HANDLE,)]


STALE_DOC_RECT = (1314, 458, 2258, 1042)
STALE_TITLE = "gh_9cad6addc1ba - 搜一搜"
CURRENT_DOC_RECT = (1314, 506, 2258, 1090)


def make_polluted_tree(*, current_title: str = ARTICLE_TITLE, with_name_node: bool = True):
    """污染窗口树：陈旧 document（上一账号快速失败遗留）树序居首，当前文档在树尾。

    bjwrsa 2026-12-20 复测实证：复用旧搜一搜窗口时行点击在树尾追加新
    webview；文章卡片点击后当前文档原页内导航为文章标题，陈旧文档标题
    保持不变——只读首个 document 的标题信号全部落在陈旧标签上。
    """
    stale = FakeControl("DocumentControl", STALE_TITLE, STALE_DOC_RECT)
    current = FakeControl("DocumentControl", current_title, CURRENT_DOC_RECT)
    root = FakeControl("PaneControl", "", HOME_WINDOW_RECT)
    if with_name_node:
        name_bar = FakeControl("GroupControl", "", (1314, 590, 2258, 640))
        name_bar.add(FakeControl("ButtonControl", ACCOUNT_NAME, NAME_NODE_RECT))
        root.add(stale, name_bar, current)
    else:
        root.add(stale, current)
    return root, current


def test_active_tab_prefers_tree_last_document_in_polluted_window():
    # 污染窗口只读首个 document 会把陈旧标签（旧账号「搜一搜」结果页）
    # 当活动文档；树序最后者才是当前可见标签（Win32 z 序实测最顶）。
    root, _current = make_polluted_tree(current_title=ACCOUNT_NAME)
    window = make_window(HOME_HANDLE, root)
    adapter = make_adapter([window])

    tab = adapter.active_tab()

    assert tab is not None
    assert tab.title == ACCOUNT_NAME
    assert tab.tab_id == f"document:{HOME_HANDLE}"


def test_wait_for_opened_article_tab_detects_in_page_navigation_in_polluted_window():
    # 20:56 失败场景钉死：基线读取活动文档（主页账号名），文章卡片点击
    # 后当前文档原页内导航为文章标题 → 立即命中；旧实现读首个 document
    # （陈旧标签标题与基线相同被排除）→ 12s 超时。
    root, current = make_polluted_tree(current_title=ACCOUNT_NAME)
    window = make_window(HOME_HANDLE, root)
    clock = FakeClock()
    adapter = make_adapter([window], clock=clock)
    service = WechatBrowserTabService(
        adapter=adapter, monotonic=clock.monotonic, sleep=clock.sleep
    )

    baseline = service.capture_baseline()
    current.Name = ARTICLE_TITLE  # 原页内导航：当前文档标题变为文章标题。

    tab = service.wait_for_opened_article_tab(
        timeout_seconds=6.0,
        stable_delay_seconds=0.0,
        baseline=baseline,
    )

    assert tab.title == ARTICLE_TITLE


def test_close_tab_in_place_restore_in_polluted_window(monkeypatch):
    # 污染窗口下的原页内恢复：名称节点全树精确匹配可命中，点击后当前
    # 文档标题变化即视为返回主页（不发 Ctrl+W）。
    root, current = make_polluted_tree(current_title=ARTICLE_TITLE)
    window = make_window(HOME_HANDLE, root)

    def _click(handle: int, x: int, y: int) -> None:
        current.Name = ACCOUNT_NAME

    clicker = RecordingClicker(on_click=_click)
    closer = RecordingClicker()
    monkeypatch.setattr(tabs_module, "_post_message_click", clicker)
    adapter = make_adapter([window], closer=closer)

    adapter.close_tab(
        make_selected(),
        home_window_handle=HOME_HANDLE,
        restore_account_name=ACCOUNT_NAME,
    )

    assert clicker.calls == [(HOME_HANDLE, *NAME_NODE_CENTER)]
    assert closer.calls == []


class RecordingTabAdapter:
    def __init__(self):
        self.close_calls: list[tuple[BrowserTabInfo, int, str]] = []

    def list_tabs(self) -> list[BrowserTabInfo]:
        return []

    def close_tab(
        self,
        selected,
        *,
        home_window_handle: int,
        restore_account_name: str = "",
    ) -> None:
        self.close_calls.append((selected, home_window_handle, restore_account_name))


def test_service_forwards_restore_account_name():
    adapter = RecordingTabAdapter()
    service = WechatBrowserTabService(
        adapter=adapter, monotonic=FakeClock().monotonic, sleep=FakeClock().sleep
    )
    selected = make_selected()

    service.close_article_tab(selected, home_window_handle=HOME_HANDLE)
    assert adapter.close_calls == [(selected, HOME_HANDLE, "")]

    service.close_article_tab(
        selected,
        home_window_handle=HOME_HANDLE,
        restore_account_name=ACCOUNT_NAME,
    )
    assert adapter.close_calls[-1] == (selected, HOME_HANDLE, ACCOUNT_NAME)


class FakeTabListAdapter:
    """list_tabs/active_tab 可控的标签适配器替身。"""

    def __init__(self, tabs: list[BrowserTabInfo] | None = None):
        self._tabs = list(tabs or [])
        self.active: BrowserTabInfo | None = None

    def add(self, tab: BrowserTabInfo) -> None:
        self._tabs.append(tab)

    def list_tabs(self) -> list[BrowserTabInfo]:
        return list(self._tabs)

    def active_tab(self) -> BrowserTabInfo | None:
        return self.active

    def close_tab(
        self,
        selected,
        *,
        home_window_handle: int,
        restore_account_name: str = "",
    ) -> None:
        return None


class SelectPattern:
    def __init__(self, on_select):
        self._on_select = on_select

    def Select(self) -> None:
        self._on_select()


class FakeTabControl:
    def __init__(self, on_select=None):
        self._on_select = on_select

    def GetSelectionItemPattern(self):
        return SelectPattern(self._on_select)


def make_tab(
    tab_id: str,
    title: str,
    *,
    owner_handle: int = HOME_HANDLE,
    rect: tuple = NAME_NODE_RECT,
    control=None,
) -> BrowserTabInfo:
    return BrowserTabInfo(
        tab_id=tab_id,
        owner_handle=owner_handle,
        title=title,
        rect=rect,
        is_active=False,
        control=control,
    )


def make_tab_service(adapter: FakeTabListAdapter, clock: FakeClock | None = None):
    clock = clock or FakeClock(step=0.05)
    return WechatBrowserTabService(
        adapter=adapter, monotonic=clock.monotonic, sleep=clock.sleep
    )


def test_capture_home_tab_returns_active_tab():
    home = make_tab("document:300", ACCOUNT_NAME)
    adapter = FakeTabListAdapter([home])
    adapter.active = home

    assert make_tab_service(adapter).capture_home_tab() is home


def test_ensure_home_tab_active_true_when_home_stays_active():
    # 原页内 document 标签流程：关闭文章后活动标签仍是主页 tab_id，直接命中。
    home = make_tab("document:300", ACCOUNT_NAME)
    adapter = FakeTabListAdapter([home])
    adapter.active = home

    assert make_tab_service(adapter).ensure_home_tab_active(home, timeout_seconds=1.0) is True


def test_ensure_home_tab_active_selects_home_via_uia_pattern():
    article = make_tab("article-tab", ARTICLE_TITLE)
    adapter = FakeTabListAdapter([article])
    home_box: list = []

    def _make_home() -> BrowserTabInfo:
        # BrowserTabInfo 是 frozen dataclass：control 只能在构造时注入，
        # Select 回调通过 home_box 间接引用主页标签。
        return make_tab(
            "home-tab",
            ACCOUNT_NAME,
            control=FakeTabControl(
                on_select=lambda: setattr(adapter, "active", home_box[0])
            ),
        )

    home = _make_home()
    home_box.append(home)
    adapter.add(home)
    adapter.active = article

    result = make_tab_service(adapter).ensure_home_tab_active(home, timeout_seconds=1.0)

    assert result is True
    assert adapter.active is home


def test_ensure_home_tab_active_falls_back_to_post_message_click(monkeypatch):
    # 标签控件不支持 Select 模式时回退 PostMessage 点击标签坐标（无真实鼠标）。
    article = make_tab("article-tab", ARTICLE_TITLE)
    home_rect = (1310, 40, 1410, 60)
    home = make_tab("home-tab", ACCOUNT_NAME, rect=home_rect)
    adapter = FakeTabListAdapter([home, article])
    adapter.active = article
    clicker = RecordingClicker(
        on_click=lambda handle, x, y: setattr(adapter, "active", home)
    )
    monkeypatch.setattr(tabs_module, "_post_message_click", clicker)

    result = make_tab_service(adapter).ensure_home_tab_active(home, timeout_seconds=1.0)

    assert result is True
    assert clicker.calls == [(HOME_HANDLE, 1360, 50)]


def test_ensure_home_tab_active_false_when_home_tab_gone():
    article = make_tab("article-tab", ARTICLE_TITLE)
    adapter = FakeTabListAdapter([article])
    adapter.active = article
    gone = make_tab("home-tab", ACCOUNT_NAME)

    result = make_tab_service(adapter, clock=FakeClock(step=2.0)).ensure_home_tab_active(
        gone, timeout_seconds=1.0
    )

    assert result is False


class FakeUser32:
    """close_wechat_window 的 Win32 替身：记录 WM_CLOSE，IsWindow 跟随开关。"""

    def __init__(self, *, closes_on_wm_close: bool = True):
        self.window_open = True
        self._closes_on_wm_close = closes_on_wm_close
        self.post_calls: list[tuple] = []

    def PostMessageW(self, hwnd, msg, w_param, l_param):
        self.post_calls.append((hwnd, msg))
        if self._closes_on_wm_close:
            self.window_open = False
        return 1

    def IsWindow(self, hwnd):
        return 1 if self.window_open else 0


def test_close_wechat_window_prefers_wm_close():
    user32 = FakeUser32()

    method = tabs_module.close_wechat_window(
        HOME_HANDLE,
        user32=user32,
        sleep=lambda _seconds: None,
        monotonic=FakeClock(step=0.05).monotonic,
    )

    assert method == "WM_CLOSE"
    assert user32.post_calls == [(HOME_HANDLE, tabs_module.WM_CLOSE)]


def test_close_wechat_window_escalates_to_ctrl_w(monkeypatch):
    # 微信窗口忽略 WM_CLOSE 时升级到已验证的激活+Ctrl+W 路径。
    user32 = FakeUser32(closes_on_wm_close=False)
    monkeypatch.setattr(
        tabs_module, "_send_ctrl_w_to_foreground", lambda handle: setattr(user32, "window_open", False)
    )

    method = tabs_module.close_wechat_window(
        HOME_HANDLE,
        user32=user32,
        sleep=lambda _seconds: None,
        monotonic=FakeClock(step=0.05).monotonic,
    )

    assert method == "Ctrl+W"


def test_close_wechat_window_raises_when_window_survives(monkeypatch):
    user32 = FakeUser32(closes_on_wm_close=False)
    monkeypatch.setattr(tabs_module, "_send_ctrl_w_to_foreground", lambda _handle: None)

    with pytest.raises(RuntimeError, match="窗口仍然存在"):
        tabs_module.close_wechat_window(
            HOME_HANDLE,
            user32=user32,
            timeout_seconds=0.5,
            sleep=FakeClock(step=5.0).sleep,
            monotonic=FakeClock(step=5.0).monotonic,
        )