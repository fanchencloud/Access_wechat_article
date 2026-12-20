"""Linux 标签层适配器（Task 3 V7 结论 + spec §5.1 步骤序列边界决定）。

C10 修正：文章打开在新的 WeChatAppEx 窗口（独立 frame，自带标签条与
「重新加载/后退/前进」按钮）；主页窗口与文章窗口是并列 frame。
V7：标签条为 `page tab list` → panel 链 → `page tab`（name=文章标题）；
close 按钮（button name='关闭'，actions=2）仅存在于活动标签——关非活动
标签须先对其 page tab do_action(0) 激活。

关闭时序（协议钩子封装在 close 内部，编排层不改）：
① exists 探测「重新加载」→ press（C4：强制主文档走真实网络供 MITM
   捕获）；找不到 → 降级跳过并写日志诊断（C8 版本漂移防御）。
② 轮询 document-title 直至与 reload 前基线不同（重渲染信号）；超时
   不 raise（对齐 close_as_capture_deadline 语义——捕获由编排侧
   deadline 驱动）。适配器不触碰捕获层（决策记录 #3）。
③ 关闭：非活动先 press page tab 激活 → press close 按钮；
   do_action 返回 True 即确认（V7）。
"""
from __future__ import annotations

import logging
import time
from collections.abc import Callable, Iterator
from typing import Any

from src.modules.window.linux_atspi_bridge import atspi_call
from src.modules.window.linux_home_window_finder import HOME_WINDOW_TITLES
from src.modules.window.wechat_browser_tabs import normalize_article_title
from src.modules.window.window_models import BrowserTabInfo

RELOAD_BUTTON_NAME = "重新加载"
CLOSE_BUTTON_NAME = "关闭"
BUTTON_ROLE = "button"
PAGE_TAB_ROLE = "page tab"
TAB_TREE_MAX_DEPTH = 10
POLL_INTERVAL_SECONDS = 0.1
FRAME_TAB_ID_PREFIX = "frame:"

logger = logging.getLogger(__name__)


def _iter_dicts(node: Any) -> Iterator[dict]:
    if not isinstance(node, dict):
        return
    yield node
    for child in node.get("children") or []:
        yield from _iter_dicts(child)


class AtspiWechatBrowserTabAdapter:
    """方法面对齐 UiaWechatBrowserTabAdapter（service 消费
    list_tabs/active_tab/close_tab）；工厂签名钉死
    document_return_timeout_seconds=（window_runtime_factory.py:122-126）。
    """

    def __init__(
        self,
        *,
        document_return_timeout_seconds: float = 3.0,
        bridge: Callable[..., Any] | None = None,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._document_return_timeout_seconds = max(
            0.1, float(document_return_timeout_seconds)
        )
        self._bridge: Callable[..., Any] = (
            bridge if bridge is not None else atspi_call
        )
        self._monotonic = monotonic
        self._sleep = sleep

    # ---------- 读取侧 ----------

    def list_tabs(self) -> list[BrowserTabInfo]:
        result: list[BrowserTabInfo] = []
        for frame_name in self._article_frame_names():
            tree = self._dump_tree(frame_name)
            tabs = self._tabs_from_tree(frame_name, tree)
            if tabs:
                result.extend(tabs)
                continue
            # 某些窗口形态不暴露标签条：退回窗口级标签（document title）。
            document_title = self._document_title(frame_name).strip()
            if document_title:
                result.append(self._window_tab(frame_name, document_title))
        return result

    def active_tab(self) -> BrowserTabInfo | None:
        for tab in self.list_tabs():
            if tab.is_active:
                return tab
        return None

    def _article_frame_names(self) -> list[str]:
        """app-list 中非主页 frame 即文章窗口（C10：并列 frame）。"""

        try:
            apps = self._bridge("app-list") or []
        except Exception:
            return []
        names: list[str] = []
        home_titles = {normalize_article_title(title) for title in HOME_WINDOW_TITLES}
        for app in apps:
            for frame in app.get("frames") or []:
                name = str(frame.get("name") or "")
                if name and normalize_article_title(name) not in home_titles:
                    names.append(name)
        return names

    def _dump_tree(self, frame_name: str) -> dict:
        try:
            tree = self._bridge(
                "dump-tree",
                {"frame": frame_name, "max_depth": TAB_TREE_MAX_DEPTH},
            )
        except Exception:
            return {}
        return tree if isinstance(tree, dict) else {}

    def _tabs_from_tree(
        self,
        frame_name: str,
        tree: dict,
    ) -> list[BrowserTabInfo]:
        tabs: list[BrowserTabInfo] = []
        for index, node in enumerate(self._iter_page_tabs(tree)):
            tabs.append(
                BrowserTabInfo(
                    tab_id=f"{FRAME_TAB_ID_PREFIX}{frame_name}#{index}",
                    owner_handle=0,
                    title=str(node.get("name") or ""),
                    rect=tuple(int(value) for value in (node.get("rect") or [])[:4]),
                    # V7：close 子节点仅活动标签有 → 有 close 即活动。
                    is_active=self._has_close_child(node),
                    control={"frame": frame_name, "tab_index": index},
                )
            )
        return tabs

    @staticmethod
    def _iter_page_tabs(tree: dict) -> Iterator[dict]:
        for node in _iter_dicts(tree):
            if str(node.get("role") or "") == PAGE_TAB_ROLE:
                yield node

    @staticmethod
    def _has_close_child(page_tab: dict) -> bool:
        return any(
            str(child.get("role") or "") == BUTTON_ROLE
            and CLOSE_BUTTON_NAME in str(child.get("name") or "")
            for child in page_tab.get("children") or []
        )

    def _window_tab(self, frame_name: str, title: str) -> BrowserTabInfo:
        return BrowserTabInfo(
            tab_id=f"{FRAME_TAB_ID_PREFIX}{frame_name}",
            owner_handle=0,
            title=title,
            rect=(0, 0, 0, 0),
            is_active=True,
            control={"frame": frame_name},
        )

    def _document_title(self, frame_name: str) -> str:
        try:
            result = self._bridge("document-title", {"frame": frame_name}) or {}
        except Exception:
            return ""
        return str(result.get("title") or "")

    # ---------- 关闭侧 ----------

    def close_tab(
        self,
        selected: BrowserTabInfo,
        *,
        home_window_handle: int,
        restore_account_name: str = "",
    ) -> None:
        # restore_account_name 仅 Windows 搜一搜原页内流程使用（点击公众号
        # 名称原页内返回主页）；Linux 标签走 frame reload+close，忽略该参数。
        if normalize_article_title(selected.title) in {
            normalize_article_title(title) for title in HOME_WINDOW_TITLES
        }:
            raise RuntimeError("拒绝关闭公众号主页窗口/标签")
        frame_name = self._frame_name_of(selected)

        # spec §5.1：reload 触发 + 重渲染等待封装在关闭内部（协议钩子）。
        self._reload_hook(frame_name)
        self._close_tab_node(frame_name, selected)

    def _frame_name_of(self, selected: BrowserTabInfo) -> str:
        control = getattr(selected, "control", None)
        if isinstance(control, dict) and control.get("frame"):
            return str(control["frame"])
        tab_id = str(getattr(selected, "tab_id", "") or "")
        if tab_id.startswith(FRAME_TAB_ID_PREFIX):
            return tab_id[len(FRAME_TAB_ID_PREFIX):].split("#", 1)[0]
        raise RuntimeError(f"无法从标签解析文章 frame：{tab_id!r}")

    def _reload_hook(self, frame_name: str) -> None:
        if not self._reload_button_exists(frame_name):
            # C8 版本漂移/无工具栏窗口：降级跳过 reload，直接走关闭；
            # 主文档捕获由编排侧 deadline 语义兜底。
            logger.warning(
                "未找到「重新加载」按钮（frame=%s），跳过 reload 触发直接关闭",
                frame_name,
            )
            return
        baseline = self._document_title(frame_name)
        try:
            result = (
                self._bridge(
                    "press",
                    {
                        "frame": frame_name,
                        "role": BUTTON_ROLE,
                        "name_contains": RELOAD_BUTTON_NAME,
                    },
                )
                or {}
            )
        except Exception as press_error:
            logger.warning(
                "「重新加载」press 失败（frame=%s）：%s，跳过重渲染等待",
                frame_name,
                press_error,
            )
            return
        if not result.get("pressed"):
            logger.warning(
                "「重新加载」按钮未按下（frame=%s），跳过重渲染等待",
                frame_name,
            )
            return
        self._wait_until_title_changes(frame_name, baseline)

    def _reload_button_exists(self, frame_name: str) -> bool:
        try:
            exists = (
                self._bridge(
                    "exists",
                    {
                        "frame": frame_name,
                        "role": BUTTON_ROLE,
                        "name_contains": RELOAD_BUTTON_NAME,
                    },
                )
                or {}
            )
        except Exception:
            return False
        return bool(exists.get("found"))

    def _wait_until_title_changes(self, frame_name: str, baseline: str) -> None:
        """轮询 document-title 直至与基线不同（重渲染信号）。

        超时不 raise：对齐 close_as_capture_deadline 语义——捕获完成
        由编排侧 deadline 驱动，适配器只做有界等待。
        """

        deadline = (
            self._monotonic() + self._document_return_timeout_seconds
        )
        while True:
            current = self._document_title(frame_name)
            if current and current != baseline:
                return
            now = self._monotonic()
            if now >= deadline:
                logger.warning(
                    "文章重渲染等待超时（frame=%s），继续关闭",
                    frame_name,
                )
                return
            self._sleep(min(POLL_INTERVAL_SECONDS, max(0.0, deadline - now)))

    def _close_tab_node(self, frame_name: str, selected: BrowserTabInfo) -> None:
        if not selected.is_active:
            # V7：close 按钮仅活动标签有 → 先 press 该 page tab 激活。
            activate = (
                self._bridge(
                    "press",
                    {
                        "frame": frame_name,
                        "role": PAGE_TAB_ROLE,
                        "name_contains": str(selected.title or ""),
                    },
                )
                or {}
            )
            if not activate.get("pressed"):
                raise RuntimeError(
                    f"非活动文章标签激活失败，拒绝关闭：{selected.title}"
                )
        result = (
            self._bridge(
                "press",
                {
                    "frame": frame_name,
                    "role": BUTTON_ROLE,
                    "name_contains": CLOSE_BUTTON_NAME,
                },
            )
            or {}
        )
        if not result.get("pressed"):
            # do_action 返回 True 即确认关闭（V7 验证）；False 拒绝谎报。
            raise RuntimeError("文章标签关闭按钮未按下，拒绝报告已关闭")