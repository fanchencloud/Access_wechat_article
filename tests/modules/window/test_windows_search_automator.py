"""Windows 搜一搜自动化（WindowsSearchAutomator）测试。

直播验证钉死的路径（scratch 探索轮 9/11/12/16/22/26/28/35）用假 seams 编排：
- 主窗口 = Weixin.exe + 标题「微信」，按最大 rect 选取（弹窗标题「Weixin」
  同样命中标题过滤，round 34 实证）；
- 搜索框 = 主窗口本地 (150,60) PostMessage 点击 → 弹窗（Qt*QWindowToolSaveBits）；
- WM_CHAR \x01 + 标识符输入主窗口 → 弹窗本地 (100,126) 行点击 → 搜一搜窗口
  document「{identifier} - 搜一搜」（已有搜一搜时复用，round 28/35）；
- 结果页账号卡片 ButtonControl 含「账号描述」→ 卡片内最上最左名称节点
  PostMessage 点击 → document 标题变化 = 原页内主页加载完成。
- 结果轮询超时整体重试一次（round 25：输入可能静默失败）；重试轮先
  重新探测下拉弹窗（行点击导航会销毁弹窗，E2E 2026-12-20 实证），不
  可用则重新激活主窗口后点击搜索框唤起（前台被抢时点击无效，bjwrsa
  2026-12-20 实证），行点击异常也进入下一轮而非崩溃；每轮输入前都
  重新激活主窗口（WM_CHAR 可能静默丢失）。
- 行点击落空兜底：主轮询超时且下拉框仍在场时补发回车键提交搜索；
  弹窗已销毁则门控拒绝（盲目回车可能误触他处）。
- 结果页判别三信号：①标题含标识符（扫描全部 document）；②标题含
  「搜一搜」但账号卡片聚合名含标识符（CJK 名搜索标题为认证主体名，
  E2E 2026-12-20 实证）；③导航检测——含「搜一搜」的标题集合相对行点击
  前基线快照变化或为新窗口（微信号查询标题为账号展示名且卡片不含微信
  号时双信号落空，bjwrsa 批量测试 2026-12-20 实证）。
- 污染窗口（bjwrsa 2026-12-20 复测实证）：复用旧搜一搜窗口时行点击在
  UIA 树尾部追加新 webview，陈旧 document 居首——标题信号扫描全部
  document，卡片/无结果标记扫描限定活动文档（树序最后的有效 rect
  document）子树，主页加载检测读活动文档标题。
- diagnostics(level, message) 汇聚点转发全部过程日志；轮询超时转储观察
  到的候选窗口标题/卡片名（纯文本）。
- 失败一律 None + 日志指引；open_official_account 永不 raise。
"""
from __future__ import annotations

from src.modules.window.windows_search_automator import WindowsSearchAutomator
from src.modules.window.window_models import WindowInfo

MAIN_HANDLE = 100
POPUP_HANDLE = 200
SYSO_HANDLE = 300
IDENTIFIER = "lhktzb"
ACCOUNT_NAME = "走进老河口统战"

MAIN_WINDOW = WindowInfo(
    handle=MAIN_HANDLE,
    title="微信",
    class_name="Qt51514QWindowIcon",
    process_name="Weixin.exe",
    rect=(0, 0, 900, 650),
)
POPUP_WINDOW = WindowInfo(
    handle=POPUP_HANDLE,
    title="Weixin",
    class_name="Qt51514QWindowToolSaveBits",
    process_name="Weixin.exe",
    rect=(60, 60, 380, 340),
)
SYSO_WINDOW = WindowInfo(
    handle=SYSO_HANDLE,
    title="微信",
    class_name="Chrome_WidgetWin_0",
    process_name="WeChatAppEx.exe",
    rect=(1306, 458, 2266, 1098),
)

# 直播实测坐标：搜索框主窗口本地 (150,60)；行点击弹窗本地 (100,126)；
# 名称节点 TextControl (1450,702,1576,723) → 中心 (1513,712)。
SEARCH_BOX_POINT = (MAIN_HANDLE, 150, 60)
ROW1_POINT = (POPUP_HANDLE, 160, 186)
NAME_NODE_POINT = (SYSO_HANDLE, 1513, 712)
NAME_NODE_RECT = (1450, 702, 1576, 723)
CARD_RECT = (1450, 700, 2000, 796)


class FakeClock:
    def __init__(self, step: float = 2.0):
        self._t = 0.0
        self._step = step

    def monotonic(self) -> float:
        self._t += self._step
        return self._t

    def sleep(self, _seconds: float) -> None:
        return None


class FakeWindowLister:
    """按调用序返回窗口列表（phases 耗尽后保持最后一相）。"""

    def __init__(self, phases: list[list[WindowInfo]]):
        self._phases = phases
        self._n = 0
        self.calls = 0

    def __call__(self) -> list[WindowInfo]:
        self.calls += 1
        phase = self._phases[min(self._n, len(self._phases) - 1)]
        self._n += 1
        return list(phase)


class RecordingClicker:
    def __init__(self, on_click=None, *, raises: bool = False):
        self.calls: list[tuple[int, int, int]] = []
        self._on_click = on_click
        self._raises = raises

    def __call__(self, handle: int, x: int, y: int) -> None:
        self.calls.append((handle, x, y))
        if self._raises:
            raise RuntimeError("点击失败")
        if self._on_click is not None:
            self._on_click(handle, x, y)


class FlakyRowClicker(RecordingClicker):
    """第一次行点击抛「屏幕坐标转换为窗口坐标失败」，之后恢复正常。"""

    def __init__(self, on_click=None):
        super().__init__(on_click=on_click)
        self._row_click_done = False

    def __call__(self, handle: int, x: int, y: int) -> None:
        if (handle, x, y) == ROW1_POINT and not self._row_click_done:
            self._row_click_done = True
            self.calls.append((handle, x, y))
            raise RuntimeError("屏幕坐标转换为窗口坐标失败")
        super().__call__(handle, x, y)


class RecordingKeyTyper:
    def __init__(self):
        self.calls: list[tuple[int, str]] = []

    def __call__(self, handle: int, text: str) -> None:
        self.calls.append((handle, text))

    @property
    def typed_identifiers(self) -> list[str]:
        # \x01 = 全选替换、\r = 回车兜底提交，都不是标识符输入。
        return [text for handle, text in self.calls if text not in ("\x01", "\r")]


class RecordingActivator:
    def __init__(self):
        self.calls: list[int] = []

    def __call__(self, handle: int) -> None:
        self.calls.append(handle)


class FakeControl:
    """最小 UIA 控件替身：类型/名称/矩形/子节点/运行时 ID。"""

    def __init__(self, control_type: str, name: str = "", rect: tuple = (0, 0, 0, 0)):
        self.ControlTypeName = control_type
        self.Name = name
        self.BoundingRectangle = rect
        self.IsOffscreen = False
        self._children: list[FakeControl] = []
        self._parent: FakeControl | None = None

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


class FakeSysoTree:
    """搜一搜窗口 UIA 树：document 标题可变（点击名称后模拟原页内导航）。

    no_results_text 非空时向 document 添加无结果标记文本节点
    （probe_no_results 2026-12-20 直播探测：不存在账号的结果页含
    「暂无相关结果」TextControl）。

    stale_document_title 非空时模拟污染窗口（bjwrsa 2026-12-20 复测
    实证）：复用旧搜一搜窗口时行点击在 UIA 树尾部追加新 webview，陈旧
    document 排在当前 document 之前（BFS 发现顺序），几何停留在陈旧
    rect（顶贴窗口顶边、底不达客户区底边——直播探测 gh_ 旧标签实测）。
    stale_account_name / stale_no_results_text 分别为陈旧文档挂卡片与
    无结果标记，测试卡片/标记扫描不得越界进陈旧标签子树。
    """

    STALE_RECT = (1314, 458, 2258, 1042)
    STALE_CARD_RECT = (1450, 520, 2000, 616)

    def __init__(
        self,
        *,
        document_title: str,
        with_card: bool = True,
        account_name: str = ACCOUNT_NAME,
        no_results_text: str = "",
        stale_document_title: str = "",
        stale_account_name: str = "",
        stale_no_results_text: str = "",
    ):
        self.account_name = account_name
        self.document = FakeControl("DocumentControl", document_title, (1314, 506, 2258, 1090))
        self.root = FakeControl("PaneControl", "", (1306, 458, 2266, 1098))
        self.stale_document: FakeControl | None = None
        self.stale_card: FakeControl | None = None
        if stale_document_title:
            self.stale_document = FakeControl(
                "DocumentControl", stale_document_title, self.STALE_RECT
            )
            if stale_no_results_text:
                self.stale_document.add(
                    FakeControl(
                        "TextControl", stale_no_results_text, (1450, 860, 1800, 890)
                    )
                )
            if stale_account_name:
                self.stale_card = FakeControl(
                    "ButtonControl",
                    f"{stale_account_name} 公众号 账号描述: 陈旧结果页卡片",
                    self.STALE_CARD_RECT,
                )
                self.stale_card.add(
                    FakeControl(
                        "TextControl", stale_account_name, (1500, 540, 1600, 560)
                    )
                )
                self.stale_document.add(self.stale_card)
            self.root.add(self.stale_document)
        self.root.add(self.document)
        if no_results_text:
            self.document.add(
                FakeControl("TextControl", no_results_text, (1450, 900, 1800, 930))
            )
        if with_card:
            card = FakeControl(
                "ButtonControl",
                f"{account_name} 公众号 账号描述: 通过发挥新媒体传播优势，深入解读统一战线理论政策",
                CARD_RECT,
            )
            card.add(
                FakeControl("TextControl", account_name, NAME_NODE_RECT),
                FakeControl("TextControl", "公众号", (1590, 702, 1650, 723)),
                FakeControl(
                    "TextControl",
                    "通过发挥新媒体传播优势，深入解读统一战线理论政策",
                    (1450, 730, 2000, 770),
                ),
                FakeControl("TextControl", "11篇原创内容", (1450, 775, 1600, 795)),
            )
            self.card = card
            self.document.add(card)
        else:
            self.card = None

    def navigate_home(self) -> None:
        self.document.Name = self.account_name


class FakeControlFactory:
    def __init__(self, trees: dict[int, FakeControl]):
        self._trees = trees

    def __call__(self, handle: int):
        tree = self._trees.get(int(handle))
        return tree.root if tree is not None else FakeControl("PaneControl")


def make_automator(
    *,
    phases: list[list[WindowInfo]],
    tree: FakeSysoTree | None = None,
    clicker: RecordingClicker | None = None,
    clock: FakeClock | None = None,
    timeout: float = 3.0,
    diagnostics=None,
):
    clock = clock or FakeClock()
    clicker = clicker or RecordingClicker(
        on_click=lambda handle, _x, _y: handle == SYSO_HANDLE
        and tree is not None
        and tree.navigate_home()
    )
    lister = FakeWindowLister(phases)
    automator = WindowsSearchAutomator(
        timeout_seconds=timeout,
        window_lister=lister,
        activator=RecordingActivator(),
        clicker=clicker,
        key_typer=RecordingKeyTyper(),
        control_factory=FakeControlFactory(
            {SYSO_HANDLE: tree} if tree is not None else {}
        ),
        sleep=clock.sleep,
        monotonic=clock.monotonic,
        diagnostics=diagnostics,
    )
    return automator, lister, clicker


HAPPY_PHASES = [
    [MAIN_WINDOW],  # 主窗口轮询
    [MAIN_WINDOW],  # 激活后刷新
    [MAIN_WINDOW],  # 点击前弹窗检查（无弹窗 → 点击搜索框）
    [MAIN_WINDOW, POPUP_WINDOW],  # 弹窗轮询
    [MAIN_WINDOW, POPUP_WINDOW, SYSO_WINDOW],  # 搜一搜出现
]


def test_open_account_happy_path_clicks_search_box_row_and_name():
    tree = FakeSysoTree(document_title=f"{IDENTIFIER} - 搜一搜")
    automator, _lister, clicker = make_automator(phases=HAPPY_PHASES, tree=tree)

    result = automator.open_official_account(IDENTIFIER)

    assert result is not None
    assert result.handle == SYSO_HANDLE
    assert result.rect == SYSO_WINDOW.rect
    assert result.process_name == "WeChatAppEx.exe"
    assert result.control is tree.root
    # 搜索框点击 → 行点击 → 名称节点点击（全部 PostMessage，无系统鼠标）。
    assert clicker.calls == [SEARCH_BOX_POINT, ROW1_POINT, NAME_NODE_POINT]


def test_open_account_activates_main_then_syso():
    tree = FakeSysoTree(document_title=f"{IDENTIFIER} - 搜一搜")
    automator, _lister, _clicker = make_automator(phases=HAPPY_PHASES, tree=tree)

    automator.open_official_account(IDENTIFIER)

    # 初始激活 → 每轮输入前再激活（前台被抢时 WM_CHAR 可能静默丢失）
    # → 找到结果页后激活搜一搜窗口。
    assert automator._activator.calls == [MAIN_HANDLE, MAIN_HANDLE, SYSO_HANDLE]


def test_open_account_types_select_all_then_identifier():
    tree = FakeSysoTree(document_title=f"{IDENTIFIER} - 搜一搜")
    automator, _lister, _clicker = make_automator(phases=HAPPY_PHASES, tree=tree)

    automator.open_official_account(IDENTIFIER)

    # \x01 全选替换原内容（round 12 方法 A），再输入标识符。
    assert automator._key_typer.calls == [
        (MAIN_HANDLE, "\x01"),
        (MAIN_HANDLE, IDENTIFIER),
    ]


def test_open_account_empty_identifier_returns_none_with_guidance(caplog):
    automator, _lister, clicker = make_automator(phases=HAPPY_PHASES)

    with caplog.at_level("WARNING"):
        result = automator.open_official_account("  ")

    assert result is None
    assert "账号标识为空" in caplog.text
    assert clicker.calls == []


def test_open_account_without_main_window_returns_none(caplog):
    automator, _lister, clicker = make_automator(phases=[[]])

    with caplog.at_level("WARNING"):
        result = automator.open_official_account(IDENTIFIER)

    assert result is None
    assert "未找到微信主窗口" in caplog.text
    assert clicker.calls == []


def test_open_account_popup_timeout_guides_without_row_click(caplog):
    # 相位始终无弹窗：点击搜索框后轮询超时。
    automator, _lister, clicker = make_automator(phases=[[MAIN_WINDOW]])

    with caplog.at_level("WARNING"):
        result = automator.open_official_account(IDENTIFIER)

    assert result is None
    assert "下拉框" in caplog.text
    assert clicker.calls == [SEARCH_BOX_POINT]


def test_open_account_reuses_existing_popup_without_search_box_click():
    # 弹窗已存在（用户遗留）：直接使用，不再点击搜索框（避免 toggle 关闭）。
    phases = [
        [MAIN_WINDOW, POPUP_WINDOW],
        [MAIN_WINDOW, POPUP_WINDOW],
        [MAIN_WINDOW, POPUP_WINDOW],
        [MAIN_WINDOW, POPUP_WINDOW, SYSO_WINDOW],
    ]
    tree = FakeSysoTree(document_title=f"{IDENTIFIER} - 搜一搜")
    automator, _lister, clicker = make_automator(phases=phases, tree=tree)

    result = automator.open_official_account(IDENTIFIER)

    assert result is not None
    assert SEARCH_BOX_POINT not in clicker.calls
    assert ROW1_POINT in clicker.calls
    assert NAME_NODE_POINT in clicker.calls


def test_open_account_no_results_retries_input_then_fails(caplog):
    # 结果页 document 始终是别的查询：行点击后轮询超时 → 整体重试一次。
    tree = FakeSysoTree(document_title="xyz - 搜一搜")
    automator, _lister, clicker = make_automator(phases=HAPPY_PHASES, tree=tree)

    with caplog.at_level("WARNING"):
        result = automator.open_official_account(IDENTIFIER)

    assert result is None
    assert "搜索结果" in caplog.text
    assert automator._key_typer.typed_identifiers == [IDENTIFIER, IDENTIFIER]
    assert clicker.calls.count(ROW1_POINT) == 2
    assert NAME_NODE_POINT not in clicker.calls


def test_open_account_without_account_card_returns_none(caplog):
    tree = FakeSysoTree(document_title=f"{IDENTIFIER} - 搜一搜", with_card=False)
    automator, _lister, clicker = make_automator(phases=HAPPY_PHASES, tree=tree)

    with caplog.at_level("WARNING"):
        result = automator.open_official_account(IDENTIFIER)

    assert result is None
    assert "账号卡片" in caplog.text
    assert NAME_NODE_POINT not in clicker.calls


def test_open_account_no_result_marker_fails_fast(caplog):
    # probe_no_results 2026-12-20 直播探测：不存在账号（gh_9cad6addc1ba）
    # 的结果页 TextControl 为「暂无相关结果」。命中标记即判公众号不存在，
    # 不再空耗双倍卡片预算。
    tree = FakeSysoTree(
        document_title=f"{IDENTIFIER} - 搜一搜",
        with_card=False,
        no_results_text="暂无相关结果",
    )
    automator, _lister, clicker = make_automator(phases=HAPPY_PHASES, tree=tree)

    with caplog.at_level("WARNING"):
        result = automator.open_official_account(IDENTIFIER)

    assert result is None
    assert "不存在" in caplog.text
    assert NAME_NODE_POINT not in clicker.calls


def test_open_account_card_wins_over_no_result_marker():
    # 页面同时出现账号卡片与标记文本（混排结果）时以卡片为准，流程继续。
    tree = FakeSysoTree(
        document_title=f"{IDENTIFIER} - 搜一搜",
        with_card=True,
        no_results_text="暂无相关结果",
    )
    automator, _lister, clicker = make_automator(phases=HAPPY_PHASES, tree=tree)

    result = automator.open_official_account(IDENTIFIER)

    assert result is not None
    assert NAME_NODE_POINT in clicker.calls


def test_open_account_home_navigation_timeout_returns_none(caplog):
    # 点击名称后 document 标题不变（导航未完成）→ 超时失败。
    tree = FakeSysoTree(document_title=f"{IDENTIFIER} - 搜一搜")
    clicker = RecordingClicker()  # 无 navigate_home 副作用。
    automator, _lister, _clicker = make_automator(
        phases=HAPPY_PHASES, tree=tree, clicker=clicker
    )

    with caplog.at_level("WARNING"):
        result = automator.open_official_account(IDENTIFIER)

    assert result is None
    assert "主页未加载" in caplog.text
    assert NAME_NODE_POINT in clicker.calls


def test_open_account_never_raises_on_seam_exception(caplog):
    clicker = RecordingClicker(raises=True)
    automator, _lister, _clicker = make_automator(phases=HAPPY_PHASES, clicker=clicker)

    with caplog.at_level("WARNING"):
        result = automator.open_official_account(IDENTIFIER)

    assert result is None
    assert "异常" in caplog.text


def test_open_account_cjk_entity_title_matches_via_account_card():
    # E2E 2026-12-20：按公众号名搜索时结果页标题是认证主体名而非查询词
    # （「走进老河口统战」→「老河口市委统战部 - 搜一搜」），标识符不在
    # 标题里，但账号卡片聚合名包含它 → 卡片兜底判别命中，流程继续。
    tree = FakeSysoTree(document_title="老河口市委统战部 - 搜一搜")
    automator, _lister, clicker = make_automator(
        phases=HAPPY_PHASES, tree=tree
    )

    result = automator.open_official_account(ACCOUNT_NAME)

    assert result is not None
    assert result.handle == SYSO_HANDLE
    # 标识符按原样输入（CJK），名称节点点击触发原页内导航。
    assert automator._key_typer.typed_identifiers == [ACCOUNT_NAME]
    assert clicker.calls == [SEARCH_BOX_POINT, ROW1_POINT, NAME_NODE_POINT]


def test_open_account_reopen_popup_when_dropdown_destroyed_after_row_click():
    # E2E 2026-12-20 崩溃复盘：行点击导航销毁下拉弹窗，重试轮直接对死
    # 句柄 PostMessage 抛「屏幕坐标转换为窗口坐标失败」。修复后重试轮
    # 先重新探测弹窗：已销毁 → 重新点击搜索框唤起 → 再输入与行点击。
    phases = [
        [MAIN_WINDOW],  # 主窗口轮询
        [MAIN_WINDOW],  # 激活后刷新
        [MAIN_WINDOW],  # 主流程弹窗检查（无弹窗 → 搜索框点击 #1）
        [MAIN_WINDOW, POPUP_WINDOW],  # 弹窗轮询 → 弹窗已打开
        [MAIN_WINDOW, POPUP_WINDOW],  # 尝试 1 弹窗重探测（基线快照共用此枚举）→ 弹窗仍在
        [MAIN_WINDOW, POPUP_WINDOW],  # 尝试 1 弹窗刷新
        [MAIN_WINDOW],  # 尝试 1 结果轮询迭代 1：无弹窗无搜一搜
        [MAIN_WINDOW],  # 尝试 1 结果轮询迭代 2：仍无 → 超时
        [MAIN_WINDOW],  # 尝试 1 超时转储枚举（观察候选窗口）
        [MAIN_WINDOW],  # 尝试 1 回车兜底门控：弹窗已销毁 → 不发回车
        [MAIN_WINDOW],  # 尝试 2 弹窗重探测 → None（已销毁）→ 搜索框点击 #2
        [MAIN_WINDOW, POPUP_WINDOW],  # 弹窗重开轮询
        [MAIN_WINDOW, POPUP_WINDOW],  # 尝试 2 弹窗刷新
        [MAIN_WINDOW, POPUP_WINDOW],  # 尝试 2 行点击
        [MAIN_WINDOW, POPUP_WINDOW, SYSO_WINDOW],  # 结果出现
    ]
    tree = FakeSysoTree(document_title=f"{IDENTIFIER} - 搜一搜")
    automator, _lister, clicker = make_automator(phases=phases, tree=tree)

    result = automator.open_official_account(IDENTIFIER)

    assert result is not None
    assert result.handle == SYSO_HANDLE
    # 搜索框点击两次（重开弹窗）、行点击两次、名称节点一次。
    assert clicker.calls == [
        SEARCH_BOX_POINT,
        ROW1_POINT,
        SEARCH_BOX_POINT,
        ROW1_POINT,
        NAME_NODE_POINT,
    ]
    assert automator._key_typer.typed_identifiers == [IDENTIFIER, IDENTIFIER]
    # 弹窗已销毁时回车兜底门控拒绝发送（盲目回车可能误触他处）。
    assert all(text != "\r" for _handle, text in automator._key_typer.calls)


def test_open_account_row_click_exception_retries_without_crash(caplog):
    # 行点击对已销毁弹窗抛异常时不崩溃（E2E 2026-12-20 崩溃复盘）：
    # 捕获后进入下一轮重试，第二轮成功。
    tree = FakeSysoTree(document_title=f"{IDENTIFIER} - 搜一搜")
    clicker = FlakyRowClicker(
        on_click=lambda handle, _x, _y: handle == SYSO_HANDLE
        and tree.navigate_home()
    )
    automator, _lister, _clicker = make_automator(
        phases=HAPPY_PHASES, tree=tree, clicker=clicker
    )

    with caplog.at_level("INFO"):
        result = automator.open_official_account(IDENTIFIER)

    assert result is not None
    assert clicker.calls.count(ROW1_POINT) == 2
    assert "行点击失败" in caplog.text
    assert clicker.calls[-1] == NAME_NODE_POINT


def test_open_account_id_query_display_name_title_matches_via_navigation():
    # bjwrsa 批量测试 2026-12-20：微信号查询的结果页标题是账号展示名，
    # 卡片聚合名也不含微信号 → 标题/卡片双信号全落空；导航检测（新窗口
    # + 标题含「搜一搜」）兜底命中，流程得以继续进入主页。
    tree = FakeSysoTree(document_title="北京卫生健康 - 搜一搜", account_name="北京卫生健康")
    automator, _lister, clicker = make_automator(
        phases=[
            [MAIN_WINDOW],  # 主窗口轮询
            [MAIN_WINDOW],  # 激活后刷新
            [MAIN_WINDOW],  # 点击前弹窗检查 → 无弹窗
            [MAIN_WINDOW, POPUP_WINDOW],  # 弹窗轮询
            [MAIN_WINDOW, POPUP_WINDOW],  # 尝试 1 重探测（基线快照共用此枚举：无搜一搜窗口）
            [MAIN_WINDOW, POPUP_WINDOW, SYSO_WINDOW],  # 结果页出现（标题为展示名）
        ],
        tree=tree,
    )

    result = automator.open_official_account("bjwrsa")

    assert result is not None
    assert result.handle == SYSO_HANDLE
    assert clicker.calls == [SEARCH_BOX_POINT, ROW1_POINT, NAME_NODE_POINT]


def test_open_account_stale_results_window_unchanged_title_is_not_matched(caplog):
    # 陈旧守卫：基线快照已含旧结果页且标题未变，新查询双信号与导航检测
    # 都不命中 → 超时失败，不得误把别人的结果页当作本轮结果打开。
    tree = FakeSysoTree(document_title="旧账号 - 搜一搜")
    collected: list[tuple[str, str]] = []
    automator, _lister, clicker = make_automator(
        phases=[
            [MAIN_WINDOW],
            [MAIN_WINDOW],
            [MAIN_WINDOW],
            [MAIN_WINDOW, POPUP_WINDOW],
            [MAIN_WINDOW, POPUP_WINDOW, SYSO_WINDOW],  # 基线含旧结果页
        ],
        tree=tree,
        diagnostics=lambda level, message: collected.append((level, message)),
    )

    with caplog.at_level("INFO"):
        result = automator.open_official_account("newquery")

    assert result is None
    assert "搜索结果" in caplog.text
    assert NAME_NODE_POINT not in clicker.calls
    # 过程日志经 diagnostics 汇聚点转发：重试 info + 超时转储 warning。
    assert any(level == "info" and "重试输入与行点击" in message for level, message in collected)
    assert any(level == "warning" and "轮询超时" in message for level, message in collected)


def test_open_account_stale_results_window_navigated_matches():
    # 导航检测对标题变化命中：基线含旧结果页，行点击原页内导航到新查询
    # 结果页（标题含「搜一搜」但不含标识符，卡片聚合名也不含）→ 信号③命中。
    tree = FakeSysoTree(document_title="旧账号 - 搜一搜")

    def on_click(handle, x, y):
        if (handle, x, y) == ROW1_POINT:
            tree.document.Name = "新账号 - 搜一搜"
        elif handle == SYSO_HANDLE:
            tree.navigate_home()

    automator, _lister, clicker = make_automator(
        phases=[
            [MAIN_WINDOW],
            [MAIN_WINDOW],
            [MAIN_WINDOW],
            [MAIN_WINDOW, POPUP_WINDOW],
            [MAIN_WINDOW, POPUP_WINDOW, SYSO_WINDOW],  # 基线：旧结果页
        ],
        tree=tree,
        clicker=RecordingClicker(on_click=on_click),
    )

    result = automator.open_official_account("xyz123")

    assert result is not None
    assert result.handle == SYSO_HANDLE
    assert clicker.calls == [SEARCH_BOX_POINT, ROW1_POINT, NAME_NODE_POINT]


def test_find_results_window_identifier_in_any_document_title():
    # bjwrsa 2026-12-20 复测实证：复用旧搜一搜窗口时行点击在树尾追加新
    # webview，陈旧 document（旧标题）居首；基线集合与现状相同（导航
    # 检测③不触发），标题信号①必须扫描全部 document 才能命中新文档
    # 标题——只读首个 document 的旧实现会超时。
    tree = FakeSysoTree(
        document_title=f"{IDENTIFIER} - 搜一搜",
        stale_document_title="旧账号 - 搜一搜",
    )
    automator, _lister, _clicker = make_automator(
        phases=[[MAIN_WINDOW, POPUP_WINDOW, SYSO_WINDOW]], tree=tree
    )
    baseline = {SYSO_HANDLE: ["旧账号 - 搜一搜", f"{IDENTIFIER} - 搜一搜"]}

    window = automator._find_results_window(IDENTIFIER, baseline)

    assert window is not None
    assert window.handle == SYSO_HANDLE


def test_open_account_stale_document_window_resolves_by_title_scan():
    # 端到端污染场景：基线快照含陈旧窗口（两个 document），标识符只在
    # 新文档标题里 → 修复后流程照常走完（搜索框 → 行点击 → 名称点击
    # → 主页加载），不再 20s 超时。
    tree = FakeSysoTree(
        document_title=f"{IDENTIFIER} - 搜一搜",
        stale_document_title="旧账号 - 搜一搜",
    )
    automator, _lister, clicker = make_automator(
        phases=[
            [MAIN_WINDOW],
            [MAIN_WINDOW],
            [MAIN_WINDOW],
            [MAIN_WINDOW, POPUP_WINDOW],
            [MAIN_WINDOW, POPUP_WINDOW, SYSO_WINDOW],  # 基线快照含陈旧窗口
        ],
        tree=tree,
    )

    result = automator.open_official_account(IDENTIFIER)

    assert result is not None
    assert result.handle == SYSO_HANDLE
    assert clicker.calls == [SEARCH_BOX_POINT, ROW1_POINT, NAME_NODE_POINT]


def test_poll_home_loaded_reads_active_document_title():
    # 污染窗口中陈旧文档标题仍含「搜一搜」；主页加载检测必须看活动
    # （树序最后）文档，否则空等到超时（bjwrsa 2026-12-20 复测场景）。
    tree = FakeSysoTree(
        document_title=f"{IDENTIFIER} - 搜一搜",
        stale_document_title="旧账号 - 搜一搜",
    )
    automator, _lister, _clicker = make_automator(
        phases=[[MAIN_WINDOW]], tree=tree
    )

    tree.navigate_home()  # 活动文档标题失去标记；陈旧文档标题保持不变。

    title = automator._poll_home_loaded(SYSO_HANDLE, timeout=1.0)

    assert title == tree.account_name


def test_find_account_card_ignores_stale_document_card():
    # 陈旧与新文档都挂卡片时，卡片扫描必须落在活动文档子树内——否则
    # 陈旧账号卡片先被扫到，点击坐标落在最顶 webview 的无关内容上。
    tree = FakeSysoTree(
        document_title=f"{IDENTIFIER} - 搜一搜",
        stale_document_title="旧账号 - 搜一搜",
        stale_account_name="旧账号公众号",
    )
    automator, _lister, _clicker = make_automator(
        phases=[[MAIN_WINDOW]], tree=tree
    )

    card = automator._find_account_card(SYSO_HANDLE)

    assert card is tree.card
    assert tree.stale_card is not None


def test_find_no_results_marker_ignores_stale_document():
    # 陈旧标签的「暂无相关结果」不得把当前账号误判为不存在：标记扫描
    # 同样限定活动文档子树；标记出现在活动文档自身时仍命中。
    tree = FakeSysoTree(
        document_title=f"{IDENTIFIER} - 搜一搜",
        stale_document_title="旧账号 - 搜一搜",
        stale_no_results_text="暂无相关结果",
    )
    automator, _lister, _clicker = make_automator(
        phases=[[MAIN_WINDOW]], tree=tree
    )

    assert automator._find_no_results_marker(SYSO_HANDLE) is False

    tree.document.add(FakeControl("TextControl", "暂无相关结果", (1450, 900, 1800, 930)))

    assert automator._find_no_results_marker(SYSO_HANDLE) is True


def test_open_account_diagnostics_sink_receives_module_log_warnings(caplog):
    # diagnostics 汇聚点与 _LOGGER 双通道：sink 收到 warning 文案，
    # caplog 断言（模块日志）不受影响。
    collected: list[tuple[str, str]] = []
    automator, _lister, _clicker = make_automator(
        phases=[[MAIN_WINDOW]],
        diagnostics=lambda level, message: collected.append((level, message)),
    )

    with caplog.at_level("WARNING"):
        result = automator.open_official_account(IDENTIFIER)

    assert result is None
    assert any(level == "warning" and "下拉框" in message for level, message in collected)
    assert "下拉框" in caplog.text


def test_open_account_search_timeout_dump_lists_observed_titles(caplog):
    # 轮询超时转储观察到的候选窗口（标题/基线/卡片名，纯文本），
    # 用户日志可直接归因结果页为何未被判别命中。
    tree = FakeSysoTree(document_title="xyz - 搜一搜")
    automator, _lister, _clicker = make_automator(
        phases=[
            [MAIN_WINDOW],
            [MAIN_WINDOW],
            [MAIN_WINDOW],
            [MAIN_WINDOW, POPUP_WINDOW],
            [MAIN_WINDOW, POPUP_WINDOW, SYSO_WINDOW],  # 基线含标题未变的旧结果页
        ],
        tree=tree,
    )

    with caplog.at_level("WARNING"):
        automator.open_official_account(IDENTIFIER)

    assert "轮询超时" in caplog.text
    assert "xyz - 搜一搜" in caplog.text


def test_open_account_enter_fallback_submits_when_row_click_misses():
    # bjwrsa 批量测试 2026-12-20 实证：行点击落空（下拉框关闭但结果页
    # 不导航），主轮询超时后下拉框仍在场 → 补发回车键提交搜索兜底，
    # 结果页照常打开。
    tree = FakeSysoTree(document_title=f"{IDENTIFIER} - 搜一搜")
    automator, _lister, clicker = make_automator(
        phases=[
            [MAIN_WINDOW],  # 主窗口轮询
            [MAIN_WINDOW],  # 激活后刷新
            [MAIN_WINDOW],  # 点击前弹窗检查 → 搜索框点击 #1
            [MAIN_WINDOW, POPUP_WINDOW],  # 弹窗轮询 → 弹窗
            [MAIN_WINDOW, POPUP_WINDOW],  # 尝试 1 重探测（基线快照）→ 弹窗仍在
            [MAIN_WINDOW, POPUP_WINDOW],  # 尝试 1 弹窗刷新
            [MAIN_WINDOW, POPUP_WINDOW],  # 主轮询迭代 1：无搜一搜（行点击落空）
            [MAIN_WINDOW, POPUP_WINDOW],  # 主轮询迭代 2：→ 超时
            [MAIN_WINDOW, POPUP_WINDOW],  # 超时转储枚举
            [MAIN_WINDOW, POPUP_WINDOW],  # 回车兜底门控：下拉框仍在 → 发回车
            [MAIN_WINDOW, POPUP_WINDOW, SYSO_WINDOW],  # 兜底轮询迭代 1：结果页出现 → 命中
        ],
        tree=tree,
    )

    result = automator.open_official_account(IDENTIFIER)

    assert result is not None
    assert result.handle == SYSO_HANDLE
    # 行点击只落空一次；回车兜底提交成功；标识符只输入一轮。
    assert clicker.calls.count(ROW1_POINT) == 1
    assert [text for _handle, text in automator._key_typer.calls if text == "\r"] == ["\r"]
    assert automator._key_typer.typed_identifiers == [IDENTIFIER]