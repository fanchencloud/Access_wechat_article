"""Windows 搜一搜自动化（G2 钩子的 Windows 对应实现，UIA/Win32 混合）。

直播验证钉死的实现路径（scratch 探索轮 9/11/12/16/22/26/28/35）：
- 主窗口 = Weixin.exe + 标题「微信」（Qt 定制渲染，无 UIA 控件树）。
  搜索下拉弹窗标题为「Weixin」同样命中标题过滤，必须按最大 rect 选取
  主窗口；弹窗 = Weixin.exe + Qt*QWindowToolSaveBits 类名（版本无关的
  「qwindowtool」片段）。Win32 EnumWindows 顶层枚举才能看到该弹窗
  （enumerate_uia_windows 的 UIA 枚举不暴露它，round 32/33 盲区实证）。
- 搜索框 = 主窗口本地坐标 (150,60)，PostMessage 点击唤起下拉弹窗。
- 文本输入 = 重新激活主窗口后向主窗口 PostMessage WM_CHAR：先 \\x01
  （全选替换原内容，round 12 方法 A）再逐字符输入标识符（0.04s/字符）。
  输入可能静默失败（round 25 实证），搜索结果轮询超时后整体重试一次；
  每轮输入前都重新激活主窗口——前台被抢时 PostMessage 点击/WM_CHAR
  可能无效（bjwrsa 2026-12-20 实证：第 2 轮搜索框点击 8s 唤不起下拉框）。
- 行点击未导航的兜底：主轮询超时且下拉框仍在场时，向主窗口补发回车键
  WM_CHAR（\\r）提交搜索（bjwrsa 2026-12-20 实证：行点击落空后下拉框
  关闭、结果页不导航，搜索框文本仍在，回车可直接提交）。
- 下拉第 1 行 = 弹窗本地坐标 (100,126)，PostMessage 点击 → 搜一搜窗口
  （WeChatAppEx.exe + Chrome_WidgetWin + 标题「微信」）打开；已有搜一搜
  窗口时行点击复用该窗口（round 28）——复用可能在同一窗口 UIA 树尾部
  追加新 webview 而非替换旧页（bjwrsa 2026-12-20 复测实证：gh_ 快速
  失败遗留的搜一搜窗口被 bjwrsa 行点击复用后，树内同时存在旧 gh_
  document 与新 bjwrsa document，只读首个 document 的标题信号全部落在
  陈旧标签上 → 20s 超时）；弹窗在搜一搜打开时也能唤起（round 35
  phase C），无需先关闭旧窗口。
- 多 webview 并存时一切 document 读取以「活动文档」为准：树序最后的有效
  rect document = 当前可见标签（Win32 z 序实测宿主 HWND 最顶，见
  wechat_document_reader.select_active_wechat_document）。标题信号扫描
  全部 document；账号卡片与无结果标记扫描限定在活动文档子树内——否则
  陈旧标签的卡片会被误点、陈旧标签的「暂无相关结果」会误判当前账号
  不存在。
- 结果页账号卡片 = ButtonControl 且 name 含「账号描述」（与 Linux 同
  特征）；公众号名称 = 卡片内最上最左的可点击文本节点（round 16/22）。
  结果页文档标题 = 标识符或认证主体名（E2E 2026-12-20：搜「走进老河
  口统战」标题为「老河口市委统战部 - 搜一搜」，与账号名不一致），
  故 _find_results_window 用标题匹配 + 卡片聚合名兜底双信号判别。
- 微信号查询的标题同样可能是账号展示名（bjwrsa 批量测试 2026-12-20：
  标题与卡片聚合名均不含微信号，双信号全落空，20s 超时失败），故追加
  第三信号「导航检测」：行点击前的搜一搜候选窗口标题快照作基线，轮询
  中标题含「搜一搜」且相对基线变化（或为新窗口）即判为结果页刚打开；
  标题未变的陈旧窗口仍被排除，守卫不失效。
- 结果页「暂无相关结果」快速失败（probe_no_results 2026-12-20 直播探测
  实证：不存在账号 gh_9cad6addc1ba 的结果页 TextControl 为「暂无相关
  结果」「你可尝试更换搜索词」）：卡片轮询阶段节流扫描该标记，命中即
  判公众号不存在，不再空耗双倍卡片预算（批量测试曾为不存在账号空等
  16s+）。
- diagnostics(level, message) 汇聚点：全部过程日志经 _report 同时转发
  调用方（HomeScanService 写入运行日志，warning 进前台摘要）；_LOGGER
  保留原样，caplog 断言与外部日志采集不受影响。
- Windows 搜一搜流程 100% 原页内导航（round 20-31 穷尽验证：无独立
  主页弹窗，中键/Ctrl+点击/双击/右键/头像/更多均无效或原页内）；点击
  公众号名称后 document 标题从「{identifier} - 搜一搜」变为公众号名
  即主页加载完成。
- 下拉弹窗在行点击导航后被销毁（E2E 2026-12-20 实证）：重试轮先重新
  探测弹窗，不可用则重新点击搜索框唤起，避免对死句柄 PostMessage 抛
  「屏幕坐标转换为窗口坐标失败」。
- 交互全部 PostMessage（WM_MOUSEMOVE/LBUTTONDOWN/LBUTTONUP、WM_CHAR）
  加窗口激活，不移动系统鼠标（RDP 会话的 Input Capture Window 可能
  截获真实点击）。

失败一律返回 None 并写日志指引（对齐 AtspiSearchAutomator 契约）；
open_official_account 内部兜底捕获异常，永不向调用方 raise。
"""
from __future__ import annotations

from collections import deque
from collections.abc import Callable
import ctypes
from ctypes import wintypes
import logging
import platform
import time
import unicodedata
from typing import Any

from src.modules.window.article_clicker import _post_message_click
from src.modules.window.uia_article_group_parser import (
    is_uia_date_text,
    is_uia_metric_text,
    normalize_uia_text,
)
from src.modules.window.wechat_document_reader import (
    list_wechat_document_controls,
    select_active_wechat_document,
)
from src.modules.window.wechat_home_window_finder import (
    WECHAT_CHROME_CLASS_MARKER,
    WECHAT_HOME_PROCESS,
    rect_to_tuple,
)
from src.modules.window.window_models import WindowInfo


class _RECT(ctypes.Structure):
    _fields_ = [
        ("left", wintypes.LONG),
        ("top", wintypes.LONG),
        ("right", wintypes.LONG),
        ("bottom", wintypes.LONG),
    ]

_LOGGER = logging.getLogger(__name__)

WEIXIN_PROCESS = "weixin.exe"  # 微信主进程（Qt 定制 UI）。
MAIN_WINDOW_TITLES = frozenset({"微信", "Weixin"})
POPUP_CLASS_MARKER = "qwindowtool"  # Qt*QWindowToolSaveBits 的版本无关片段。
SEARCH_RESULTS_MARKER = "搜一搜"  # 结果页 document 标题特征「{identifier} - 搜一搜」。
ACCOUNT_RESULT_MARKER = "账号描述"  # 账号结果卡片特征（与 Linux Atspi 同标记）。
SEARCH_BOX_OFFSET = (150, 60)  # 主窗口本地坐标（直播验证）。
DROPDOWN_ROW1_OFFSET = (100, 126)  # 下拉弹窗本地坐标（直播验证）。
ACCOUNT_NAME_MAX_LENGTH = 64  # 公众号名称长度上限（对齐 WechatHomeReader）。
_NAME_NODE_EXCLUDED_TEXT = frozenset(
    {"公众号", "服务号", "订阅号", "微信", "已关注", "发消息"}
)
_NAME_NODE_TYPE_RANK = {"buttoncontrol": 0, "hyperlinkcontrol": 1, "textcontrol": 2}

POLL_INTERVAL_SECONDS = 0.5
CHAR_DELAY_SECONDS = 0.04
ACTIVATE_WAIT_SECONDS = 0.5
DROPDOWN_SETTLE_SECONDS = 1.2
RESULT_ATTEMPTS = 2  # 输入+行点击整体重试次数（round 25：输入可能静默失败）。
# 无结果标记（probe_no_results 2026-12-20 直播探测：不存在账号的结果页）。
NO_RESULT_MARKERS = ("暂无相关结果", "你可尝试更换搜索词")
NO_RESULT_FIRST_SCAN_SECONDS = 1.0  # 首次标记扫描前等结果页正文渲染。
NO_RESULT_SCAN_INTERVAL_SECONDS = 1.5  # UIA 全树遍历昂贵，节流扫描间隔。
UIA_MAX_DEPTH = 20
UIA_MAX_NODES = 3000
CARD_UIA_MAX_DEPTH = 10
CARD_UIA_MAX_NODES = 400

WM_CHAR = 0x0102
VK_CONTROL_A = 0x1  # WM_CHAR \x01 = Ctrl+A 全选（Qt 输入框验证有效）。
SW_RESTORE = 9
_PER_MONITOR_DPI_AWARE_V2 = ctypes.c_void_p(-4)


def _match_key(text: str) -> str:
    """标题/标识符比较键：忽略大小写、空白与标点差异。"""
    normalized = unicodedata.normalize("NFKC", str(text or "")).casefold()
    return "".join(
        char
        for char in normalized
        if unicodedata.category(char).startswith(("L", "N"))
    )


def _marker_titles(titles: list[str]) -> set[str]:
    """含「搜一搜」标记的标题子集（导航检测基线只比较该子集）。"""
    return {title for title in titles if SEARCH_RESULTS_MARKER in title}


def _window_rect(hwnd: int) -> tuple[int, int, int, int]:
    user32 = ctypes.windll.user32
    rect = _RECT()
    if not user32.GetWindowRect(int(hwnd), ctypes.byref(rect)):
        return (0, 0, 0, 0)
    return (int(rect.left), int(rect.top), int(rect.right), int(rect.bottom))


def _enter_process_dpi_context() -> None:
    """对齐已验证轮次的进程级 PerMonitorV2 坐标域（重复设置失败无害）。"""
    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(_PER_MONITOR_DPI_AWARE_V2)
    except Exception:
        pass


def _process_name(process_id: int) -> str:
    try:
        import psutil

        return str(psutil.Process(int(process_id)).name() or "")
    except Exception:
        return ""


def _list_wechat_windows() -> list[WindowInfo]:
    """Win32 顶层枚举微信相关窗口；UIA 枚举不暴露 Qt 搜索下拉弹窗。"""
    if platform.system() != "Windows":
        return []
    _enter_process_dpi_context()
    user32 = ctypes.windll.user32
    allowed_processes = {WEIXIN_PROCESS, WECHAT_HOME_PROCESS}
    windows: list[WindowInfo] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def callback(hwnd, _lparam):  # noqa: ANN001, ANN202
        try:
            if not user32.IsWindowVisible(int(hwnd)):
                return True
            length = int(user32.GetWindowTextLengthW(int(hwnd)) or 0)
            if length <= 0:
                return True
            title_buffer = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(int(hwnd), title_buffer, length + 1)
            class_buffer = ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(int(hwnd), class_buffer, 256)
            process_id = wintypes.DWORD()
            user32.GetWindowThreadProcessId(int(hwnd), ctypes.byref(process_id))
            process_name = _process_name(process_id.value).lower()
            if process_name not in allowed_processes:
                return True
            windows.append(
                WindowInfo(
                    handle=int(hwnd),
                    title=title_buffer.value,
                    class_name=class_buffer.value,
                    process_name=_process_name(process_id.value),
                    rect=_window_rect(int(hwnd)),
                    visible=True,
                    is_minimized=bool(user32.IsIconic(int(hwnd))),
                )
            )
        except Exception:
            pass
        return True

    user32.EnumWindows(callback, 0)
    return windows


def _activate_window(handle: int) -> None:
    """SetForegroundWindow + AttachThreadInput 激活（scratch 验证序列）。"""
    if platform.system() != "Windows":
        raise OSError("窗口激活仅支持 Windows")
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    hwnd = int(handle)
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)
    foreground = int(user32.GetForegroundWindow() or 0)
    current_thread = int(kernel32.GetCurrentThreadId() or 0)
    foreground_thread = int(user32.GetWindowThreadProcessId(foreground, None) or 0)
    attached = False
    if foreground_thread and current_thread != foreground_thread:
        attached = bool(
            user32.AttachThreadInput(current_thread, foreground_thread, True)
        )
    try:
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
    finally:
        if attached:
            user32.AttachThreadInput(current_thread, foreground_thread, False)
    time.sleep(ACTIVATE_WAIT_SECONDS)


def _post_wm_char_text(handle: int, text: str) -> None:
    """向窗口逐字符 PostMessage WM_CHAR（0.04s/字符，直播验证）。"""
    if platform.system() != "Windows":
        raise OSError("WM_CHAR 输入仅支持 Windows")
    user32 = ctypes.windll.user32
    hwnd = int(handle)
    for char in str(text or ""):
        user32.PostMessageW(hwnd, WM_CHAR, ord(char), 0)
        time.sleep(CHAR_DELAY_SECONDS)


def _uia_control_from_handle(handle: int) -> Any:
    import uiautomation as auto

    return auto.ControlFromHandle(int(handle))


def _iter_uia_nodes(root: Any, *, max_depth: int, max_nodes: int):
    """有界 BFS 遍历 UIA 树，产出 (control, depth)。"""
    if root is None:
        return
    queue: deque[tuple[Any, int]] = deque([(root, 0)])
    seen = 0
    while queue and seen < max_nodes:
        control, depth = queue.popleft()
        seen += 1
        yield control, depth
        if depth >= max_depth:
            continue
        try:
            children = control.GetChildren() or []
        except Exception:
            children = []
        queue.extend((child, depth + 1) for child in children)


class WindowsSearchAutomator:
    """搜一搜自动化（Windows）：唤起下拉 → 输入标识 → 点第 1 行 →
    结果页点账号名称 → 等搜一搜窗口原页内加载主页。

    工厂签名对齐 AtspiSearchAutomator：无参构造可用；window_lister/
    activator/clicker/key_typer/control_factory/sleep/monotonic 为测试
    注入点（对齐 Task 9 scroller / Task 13 automator 模式）；diagnostics
    为运行日志汇聚点（HomeScanService 注入，见模块 docstring）。
    """

    def __init__(
        self,
        *,
        timeout_seconds: float = 8.0,
        window_lister: Callable[[], list[WindowInfo]] | None = None,
        activator: Callable[[int], None] | None = None,
        clicker: Callable[[int, int, int], None] | None = None,
        key_typer: Callable[[int, str], None] | None = None,
        control_factory: Callable[[int], Any] | None = None,
        sleep: Callable[[float], None] = time.sleep,
        monotonic: Callable[[], float] = time.monotonic,
        diagnostics: Callable[[str, str], None] | None = None,
    ) -> None:
        self._timeout_seconds = max(0.0, float(timeout_seconds))
        self._window_lister = window_lister or _list_wechat_windows
        self._activator = activator or _activate_window
        self._clicker = clicker or _post_message_click
        self._key_typer = key_typer or _post_wm_char_text
        self._control_factory = control_factory or _uia_control_from_handle
        self._sleep = sleep
        self._monotonic = monotonic
        self._diagnostics = diagnostics

    def _report(self, level: str, message: str) -> None:
        """模块日志 + 可选 diagnostics 汇聚点转发（sink 异常不影响主流程）。"""
        if level == "warning":
            _LOGGER.warning(message)
        else:
            _LOGGER.info(message)
        if self._diagnostics is not None:
            try:
                self._diagnostics(level, message)
            except Exception:
                pass

    def open_official_account(self, account_identifier: str) -> WindowInfo | None:
        """打开指定公众号的搜一搜原页内主页；失败返回 None（指引写入日志）。"""
        try:
            return self._open_official_account(account_identifier)
        except Exception as exc:  # 契约：永不向调用方 raise。
            self._report("warning", f"自动打开公众号异常：{exc}")
            return None

    def _open_official_account(self, account_identifier: str) -> WindowInfo | None:
        identifier = str(account_identifier or "").strip()
        if not identifier:
            self._report("warning", "账号标识为空，无法打开公众号主页。")
            return None

        timeout = self._timeout_seconds
        main_window = self._poll_main_window(timeout)
        if main_window is None:
            self._report(
                "warning",
                "未找到微信主窗口：请确认微信已启动并登录，然后重试。",
            )
            return None
        self._activator(main_window.handle)
        main_window = self._refresh_window(main_window)

        popup = self._find_popup(main_window)
        if popup is None:
            box_x = main_window.rect[0] + SEARCH_BOX_OFFSET[0]
            box_y = main_window.rect[1] + SEARCH_BOX_OFFSET[1]
            self._clicker(main_window.handle, box_x, box_y)
            popup = self._poll_popup(main_window, timeout)
        if popup is None:
            self._report(
                "warning",
                "点击搜索框后未出现搜索下拉框：请确认微信已登录，"
                "或手动点击微信左上角搜索框后重试。",
            )
            return None

        syso_window = self._type_and_open_results(main_window, popup, identifier, timeout)
        if syso_window is None:
            self._report(
                "warning",
                f"搜一搜未打开或无「{identifier}」的搜索结果："
                "请确认公众号标识有误，或稍后重试。",
            )
            return None

        self._activator(syso_window.handle)
        # 结果页卡片渲染可能显著慢于标题（bjwrsa 批量测试 2026-12-20：
        # 卡片轮询 8s 放弃，11s 后转储显示卡片已在页面上），卡片阶段给
        # 双倍预算；同时节流扫描「暂无相关结果」标记——不存在的账号
        # 永远不会出卡片，命中标记即快速失败（探测 2026-12-20 实证），
        # 不再空耗全部预算。
        card, no_results = self._poll_account_card_or_no_result(
            syso_window.handle, timeout * 2
        )
        if no_results:
            self._report(
                "warning",
                f"搜一搜结果页显示「暂无相关结果」：公众号「{identifier}」"
                "不存在或未被搜一搜收录。",
            )
            return None
        if card is None:
            self._report(
                "warning",
                f"搜一搜结果页未找到账号卡片：{identifier}（结果尚未加载或无账号卡片）。",
            )
            return None
        name_node = self._find_account_name_node(card)
        if name_node is None:
            self._report("warning", "账号结果卡片中未找到可点击的公众号名称节点。")
            return None
        rect = _node_rect(name_node)
        if not _valid_rect(rect):
            self._report("warning", "账号结果卡片中的公众号名称节点坐标无效。")
            return None
        self._clicker(
            syso_window.handle,
            (rect[0] + rect[2]) // 2,
            (rect[1] + rect[3]) // 2,
        )
        if self._poll_home_loaded(syso_window.handle, timeout) is None:
            self._report("warning", "点击公众号名称后主页未加载（文档标题未变化）。")
            return None
        return self._build_home_window(syso_window)

    # ---- 主窗口与下拉弹窗 ----

    def _poll_main_window(self, timeout: float) -> WindowInfo | None:
        deadline = self._monotonic() + max(0.0, timeout)
        while True:
            window = self._find_main_window()
            if window is not None:
                return window
            if self._monotonic() > deadline:
                return None
            self._sleep(POLL_INTERVAL_SECONDS)

    def _find_main_window(self) -> WindowInfo | None:
        candidates = [
            window
            for window in self._window_lister()
            if window.handle > 0
            and window.process_name.strip().lower() == WEIXIN_PROCESS
            and window.title.strip() in MAIN_WINDOW_TITLES
            and window.visible
            and window.has_valid_rect
        ]
        if not candidates:
            return None
        # 弹窗标题「Weixin」同样命中标题过滤：主窗口取最大 rect。
        return max(candidates, key=lambda window: _rect_area(window.rect))

    def _find_popup(self, main_window: WindowInfo) -> WindowInfo | None:
        return self._find_popup_in(self._window_lister(), main_window)

    @staticmethod
    def _find_popup_in(
        windows: list[WindowInfo], main_window: WindowInfo
    ) -> WindowInfo | None:
        for window in windows:
            if window.handle == main_window.handle:
                continue
            if window.process_name.strip().lower() != WEIXIN_PROCESS:
                continue
            if not window.visible or window.is_minimized:
                continue
            if POPUP_CLASS_MARKER in window.class_name.strip().lower():
                return window
        return None

    def _search_windows_baseline(
        self, windows: list[WindowInfo]
    ) -> dict[int, list[str]]:
        """行点击前的搜一搜候选窗口标题快照（handle → 全部 document 标题）。

        供导航检测第三信号使用：轮询中含「搜一搜」的标题集合相对快照
        变化（或新窗口）即判为结果页刚打开。快照只取一次（首轮重探测
        的枚举顺带完成，不增加枚举调用）：首轮已导航但标题/卡片双信号
        落空时，次轮轮询仍能按基线差异命中。多 document 并存（复用旧
        窗口追加 webview）时记录全部标题，避免只读首个 document 落空。
        """
        baseline: dict[int, list[str]] = {}
        for window in windows:
            if window.handle <= 0 or not window.visible:
                continue
            if window.process_name.strip().lower() != WECHAT_HOME_PROCESS:
                continue
            if WECHAT_CHROME_CLASS_MARKER not in window.class_name.strip().lower():
                continue
            baseline[window.handle] = self._document_titles(window.handle)
        return baseline

    def _poll_popup(self, main_window: WindowInfo, timeout: float) -> WindowInfo | None:
        deadline = self._monotonic() + max(0.0, timeout)
        while True:
            popup = self._find_popup(main_window)
            if popup is not None:
                return popup
            if self._monotonic() > deadline:
                return None
            self._sleep(POLL_INTERVAL_SECONDS)

    def _refresh_window(self, window: WindowInfo) -> WindowInfo:
        """激活后重读窗口 rect（最小化恢复后坐标才有效）。"""
        for candidate in self._window_lister():
            if candidate.handle == window.handle:
                return candidate
        return window

    # ---- 输入与搜索结果 ----

    def _type_and_open_results(
        self,
        main_window: WindowInfo,
        popup: WindowInfo,
        identifier: str,
        timeout: float,
    ) -> WindowInfo | None:
        """输入标识 → 点下拉第 1 行 → 等结果页；超时整体重试一次。

        行点击导航后下拉框会被关闭（E2E 2026-12-20 实证：重试轮对着已
        销毁的弹窗句柄点击 → ScreenToClient 失败）。每轮先重探弹窗，
        不在场则重新激活主窗口后点击搜索框唤起；行点击失败计入本轮
        失败进入下一轮。首轮的弹窗重探枚举顺带产出导航基线快照（见
        _search_windows_baseline）；基线只在首次行点击前取一次，重试轮
        沿用。主轮询超时且下拉框仍在场时，补发回车键提交搜索兜底
        （行点击落空不会导航，搜索框文本仍在）。
        """
        syso_window: WindowInfo | None = None
        popup_window = popup
        baseline: dict[int, list[str]] | None = None
        for attempt in range(RESULT_ATTEMPTS):
            if baseline is None:
                windows = self._window_lister()
                fresh_popup = self._find_popup_in(windows, main_window)
                baseline = self._search_windows_baseline(windows)
            else:
                fresh_popup = self._find_popup(main_window)
            if fresh_popup is not None:
                popup_window = fresh_popup
            else:
                # 重点击搜索框前重新激活主窗口：前台被抢时 PostMessage
                # 点击唤不起下拉框（bjwrsa 2026-12-20 第 2 轮实证）。
                self._activator(main_window.handle)
                box_x = main_window.rect[0] + SEARCH_BOX_OFFSET[0]
                box_y = main_window.rect[1] + SEARCH_BOX_OFFSET[1]
                self._clicker(main_window.handle, box_x, box_y)
                popup_window = self._poll_popup(main_window, timeout)
            if popup_window is None:
                self._report("info", "搜索下拉框不可用，放弃输入与行点击重试。")
                return None
            # 每轮输入前重新激活：前台被抢时 WM_CHAR 可能静默丢失。
            self._activator(main_window.handle)
            self._key_typer(main_window.handle, "\x01")  # 全选替换原内容。
            self._key_typer(main_window.handle, identifier)
            self._sleep(DROPDOWN_SETTLE_SECONDS)
            popup_window = self._refresh_window(popup_window)
            row_x = popup_window.rect[0] + DROPDOWN_ROW1_OFFSET[0]
            row_y = popup_window.rect[1] + DROPDOWN_ROW1_OFFSET[1]
            try:
                self._clicker(popup_window.handle, row_x, row_y)
            except Exception as exc:
                self._report(
                    "info", f"下拉框行点击失败（{exc}），进入下一轮重试。"
                )
                continue
            syso_window = self._poll_search_results(identifier, timeout, baseline)
            if syso_window is not None:
                return syso_window
            # 回车兜底：行点击落空（下拉框关闭但未导航）时，搜索框文本
            # 仍在，回车可直接提交搜索。仅在弹窗仍存活时发送——弹窗已
            # 关闭说明点击触发了导航或界面变化，盲目回车可能误触他处。
            if self._find_popup(main_window) is not None:
                self._report("info", "行点击未导航，补发回车键提交搜索。")
                self._key_typer(main_window.handle, "\r")
                syso_window = self._poll_search_results(
                    identifier, timeout / 2.0, baseline
                )
                if syso_window is not None:
                    return syso_window
            if attempt + 1 < RESULT_ATTEMPTS:
                self._report(
                    "info",
                    f"搜一搜结果未就绪，重试输入与行点击（attempt={attempt + 2}）。",
                )
        return None

    def _poll_search_results(
        self,
        identifier: str,
        timeout: float,
        baseline: dict[int, list[str]] | None = None,
    ) -> WindowInfo | None:
        deadline = self._monotonic() + max(0.0, timeout)
        while True:
            window = self._find_results_window(identifier, baseline)
            if window is not None:
                return window
            if self._monotonic() > deadline:
                self._report_search_timeout(identifier, baseline)
                return None
            self._sleep(POLL_INTERVAL_SECONDS)

    def _find_results_window(
        self, identifier: str, baseline: dict[int, list[str]] | None = None
    ) -> WindowInfo | None:
        expected = _match_key(identifier)
        for window in self._window_lister():
            if window.handle <= 0 or not window.visible or window.is_minimized:
                continue
            if window.process_name.strip().lower() != WECHAT_HOME_PROCESS:
                continue
            if WECHAT_CHROME_CLASS_MARKER not in window.class_name.strip().lower():
                continue
            # 扫描全部 document 而非首个：复用旧搜一搜窗口时行点击在树尾
            # 追加新 webview，陈旧 document（别的账号结果页/旧标题）仍居
            # 前（bjwrsa 2026-12-20 复测实证：只读首个 document 时标题
            # 信号全部落空 → 20s 超时）。
            titles = self._document_titles(window.handle)
            if not any(SEARCH_RESULTS_MARKER in title for title in titles):
                continue
            if expected and any(expected in _match_key(title) for title in titles):
                return window
            # E2E 2026-12-20：按公众号名搜索时结果页标题可能是账号认证
            # 主体名而非查询词（「走进老河口统战」→「老河口市委统战部 -
            # 搜一搜」），标识符不在标题里；用账号卡片聚合名兜底判别。
            # 陈旧窗口（别的账号的结果页）标题与卡片都不会命中，守卫仍有效。
            if expected and self._account_card_matches(window.handle, expected):
                return window
            # E2E 2026-12-20（bjwrsa）：微信号查询的标题同样可能是账号
            # 展示名，卡片聚合名未必含微信号，双信号全落空。第三信号：
            # 导航检测——含「搜一搜」的标题集合相对行点击前快照变化（或
            # 为新窗口）即判为结果页刚打开；标题集合未变的陈旧窗口仍排除。
            # 只比较含标记的子集：陈旧标签的非标题文本波动不触发误判。
            if baseline is not None:
                previous_titles = baseline.get(window.handle)
                if previous_titles is None:
                    return window
                if _marker_titles(previous_titles) != _marker_titles(titles):
                    return window
        return None

    def _report_search_timeout(
        self, identifier: str, baseline: dict[int, str] | None
    ) -> None:
        """轮询超时转储观察到的候选窗口（标题/基线/卡片名），纯文本供归因。"""
        try:
            observations: list[str] = []
            for window in self._window_lister():
                if len(observations) >= 4:
                    break
                if window.handle <= 0 or not window.visible or window.is_minimized:
                    continue
                if window.process_name.strip().lower() != WECHAT_HOME_PROCESS:
                    continue
                if WECHAT_CHROME_CLASS_MARKER not in window.class_name.strip().lower():
                    continue
                titles = self._document_titles(window.handle)
                title = " | ".join(title for title in titles if title)
                card_name = ""
                card = self._find_account_card(window.handle)
                if card is not None:
                    card_name = normalize_uia_text(
                        str(_safe_get(card, "Name", "") or "")
                    )
                baseline_title = " | ".join(
                    title for title in (baseline or {}).get(window.handle, []) if title
                )
                observations.append(
                    f"标题「{_truncate_for_log(title, 60) or '无'}」"
                    f"基线「{_truncate_for_log(baseline_title, 60) or '无'}」"
                    f"卡片「{_truncate_for_log(card_name, 50) or '无'}」"
                )
            self._report(
                "warning",
                f"搜一搜结果页轮询超时（标识「{identifier}」）："
                f"候选窗口 {len(observations)} 个：{'；'.join(observations) or '无'}",
            )
        except Exception as exc:
            self._report(
                "warning",
                f"搜一搜结果页轮询超时（标识「{identifier}」），观察转储失败：{exc}",
            )

    def _account_card_matches(self, handle: int, expected_key: str) -> bool:
        card = self._find_account_card(handle)
        if card is None:
            return False
        name = str(_safe_get(card, "Name", "") or "")
        return expected_key in _match_key(name)

    def _document_titles(self, handle: int) -> list[str]:
        """窗口内全部 document 标题（BFS 发现顺序；末尾 = 当前活动标签）。"""
        try:
            root = self._control_factory(handle)
            documents = list_wechat_document_controls(root)
        except Exception:
            return []
        return [str(_safe_get(document, "Name", "") or "").strip() for document in documents]

    def _active_document_title(self, handle: int) -> str:
        """当前活动 document（树序最后的有效 rect 者）的标题。"""
        try:
            root = self._control_factory(handle)
            document = select_active_wechat_document(
                list_wechat_document_controls(root)
            )
        except Exception:
            return ""
        if document is None:
            return ""
        return str(_safe_get(document, "Name", "") or "").strip()

    def _scan_root_for_active_content(self, handle: int) -> Any | None:
        """结果页内容扫描根：活动文档子树；窗口无 document 时退回窗口根。

        多 webview 并存时全树扫描会把陈旧标签的账号卡片当作当前结果
        （误点开旧账号主页）、把陈旧标签的「暂无相关结果」当作当前账号
        不存在（误判快速失败），故卡片与标记扫描都限定在活动文档内。
        """
        try:
            root = self._control_factory(handle)
        except Exception:
            return None
        document = select_active_wechat_document(
            list_wechat_document_controls(root)
        )
        return document if document is not None else root

    # ---- 账号卡片与主页加载 ----

    def _poll_account_card_or_no_result(
        self, handle: int, timeout: float
    ) -> tuple[Any | None, bool]:
        """轮询账号卡片，同时节流扫描无结果标记；返回 (card, no_result_hit)。

        不存在的账号永远不会有卡片（probe_no_results 2026-12-20 实证：
        结果页 TextControl「暂无相关结果」），命中标记即可立即失败，不必
        耗尽双倍卡片预算。卡片优先于标记：页面同时出现卡片与标记文本时
        以卡片为准（标记扫描节流，全树遍历昂贵）。
        """
        deadline = self._monotonic() + max(0.0, timeout)
        next_marker_scan_at = self._monotonic() + NO_RESULT_FIRST_SCAN_SECONDS
        while True:
            card = self._find_account_card(handle)
            if card is not None:
                return card, False
            now = self._monotonic()
            if now >= next_marker_scan_at:
                next_marker_scan_at = now + NO_RESULT_SCAN_INTERVAL_SECONDS
                if self._find_no_results_marker(handle):
                    return None, True
            if now >= deadline:
                return None, False
            self._sleep(min(POLL_INTERVAL_SECONDS, max(0.0, deadline - now)))

    def _find_no_results_marker(self, handle: int) -> bool:
        """扫描活动文档子树中的无结果标记文本（节流调用）。

        限定活动文档子树：陈旧标签（别的账号的「暂无相关结果」页）残留
        在复用的搜一搜窗口里时，全树扫描会把当前账号误判为不存在
        （bjwrsa 2026-12-20 复测场景）。
        """
        scan_root = self._scan_root_for_active_content(handle)
        if scan_root is None:
            return False
        for control, _depth in _iter_uia_nodes(
            scan_root, max_depth=UIA_MAX_DEPTH, max_nodes=UIA_MAX_NODES
        ):
            control_type = str(
                _safe_get(control, "ControlTypeName", "") or ""
            ).lower()
            if control_type not in ("textcontrol", "hyperlinkcontrol"):
                continue
            name = normalize_uia_text(str(_safe_get(control, "Name", "") or ""))
            if name and any(marker in name for marker in NO_RESULT_MARKERS):
                return True
        return False

    def _find_account_card(self, handle: int) -> Any | None:
        # 限定活动文档子树：复用旧搜一搜窗口时陈旧标签的账号卡片若先被
        # 扫到，点击坐标会落在最顶 webview 的无关内容上（或打开旧账号
        # 主页）；见 _scan_root_for_active_content。
        scan_root = self._scan_root_for_active_content(handle)
        if scan_root is None:
            return None
        for control, _depth in _iter_uia_nodes(
            scan_root, max_depth=UIA_MAX_DEPTH, max_nodes=UIA_MAX_NODES
        ):
            control_type = str(_safe_get(control, "ControlTypeName", "") or "").lower()
            if control_type != "buttoncontrol":
                continue
            name = str(_safe_get(control, "Name", "") or "")
            if ACCOUNT_RESULT_MARKER not in name:
                continue
            if _valid_rect(_node_rect(control)):
                return control
        return None

    def _find_account_name_node(self, card: Any) -> Any | None:
        """卡片内最上最左的可点击名称节点（round 16/22 验证规则）。"""
        candidates: list[tuple[tuple[int, int, int], Any]] = []
        for control, depth in _iter_uia_nodes(
            card, max_depth=CARD_UIA_MAX_DEPTH, max_nodes=CARD_UIA_MAX_NODES
        ):
            if depth == 0:
                continue  # 卡片自身 name 是聚合文本，含账号描述标记。
            control_type = str(
                _safe_get(control, "ControlTypeName", "") or ""
            ).lower()
            if control_type not in _NAME_NODE_TYPE_RANK:
                continue
            name = normalize_uia_text(str(_safe_get(control, "Name", "") or ""))
            if not name or len(name) > ACCOUNT_NAME_MAX_LENGTH:
                continue
            if name in _NAME_NODE_EXCLUDED_TEXT:
                continue
            if ACCOUNT_RESULT_MARKER in name:
                continue
            if is_uia_date_text(name) or is_uia_metric_text(name):
                continue
            rect = _node_rect(control)
            if not _valid_rect(rect):
                continue
            candidates.append(
                (
                    (
                        rect[1],
                        rect[0],
                        _NAME_NODE_TYPE_RANK.get(control_type, 9),
                    ),
                    control,
                )
            )
        if not candidates:
            return None
        return min(candidates, key=lambda item: item[0])[1]

    def _poll_home_loaded(self, handle: int, timeout: float) -> str | None:
        """等原页内导航完成：活动 document 标题不再是搜一搜结果页。

        多 webview 并存时只看活动（树序最后）document：名称点击导航的
        是活动标签，陈旧标签标题始终含「搜一搜」，读首个 document 会
        空等到超时（bjwrsa 2026-12-20 复测场景）。
        """
        deadline = self._monotonic() + max(0.0, timeout)
        while True:
            document_title = self._active_document_title(handle)
            if document_title and SEARCH_RESULTS_MARKER not in document_title:
                return document_title
            if self._monotonic() > deadline:
                return None
            self._sleep(POLL_INTERVAL_SECONDS)

    def _build_home_window(self, syso_window: WindowInfo) -> WindowInfo:
        fresh = self._refresh_window(syso_window)
        try:
            control = self._control_factory(fresh.handle)
        except Exception:
            control = None
        return WindowInfo(
            handle=fresh.handle,
            title=fresh.title,
            class_name=fresh.class_name,
            process_name=fresh.process_name,
            rect=fresh.rect,
            visible=True,
            is_minimized=False,
            control=control,
        )


def _node_rect(control: Any) -> tuple[int, int, int, int]:
    return rect_to_tuple(_safe_get(control, "BoundingRectangle", None))


def _rect_area(rect: tuple[int, int, int, int]) -> int:
    return max(0, rect[2] - rect[0]) * max(0, rect[3] - rect[1])


def _valid_rect(rect: tuple[int, int, int, int]) -> bool:
    return rect[2] > rect[0] and rect[3] > rect[1]


def _truncate_for_log(text: str, limit: int) -> str:
    """日志转储截断：超长文本保留前 limit-1 字符加省略号。"""
    value = str(text or "").strip()
    return value if len(value) <= limit else value[: limit - 1] + "…"


def _safe_get(value: Any, name: str, default: Any) -> Any:
    try:
        return getattr(value, name)
    except Exception:
        return default


__all__ = ["WindowsSearchAutomator"]