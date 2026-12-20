"""Linux 文章卡片点击器（Task 3 V9/V10 结论）。

V9：主页文章卡片是 button 节点（name="标题 阅读 N 赞 N"）；V10：AT-SPI
press（do_action）不要求窗口焦点/可见。坐标点击没有已验证实现（V2 仅
确认键盘滚动有效，按钮坐标合成点击未验证），且 Linux 主页树无“余下
N 篇”入口（V9）→ click_point 显式 raise，more-trigger 路径在 Linux
不会触发，显式报错优于误点。

未命中时携带树诊断摘要（dump_summary），便于定位卡片消失/漂移。
"""
from __future__ import annotations

from typing import Any, Callable

from src.domain.models import ArticleTarget
from src.modules.window.article_clicker import ClickResult
from src.modules.window.atspi_article_card_reader import dump_summary
from src.modules.window.linux_atspi_bridge import atspi_call
from src.modules.window.linux_x11 import list_windows

CARD_ROLE = "button"
DIAG_MAX_DEPTH = 14


class AtspiArticleClicker:
    """工厂 create_clicker() 零参构造；bridge/window_lister 为测试注入点。"""

    def __init__(
        self,
        *,
        bridge: Callable[..., Any] | None = None,
        window_lister: Callable[[], Any] | None = None,
    ) -> None:
        self._bridge: Callable[..., Any] = (
            bridge if bridge is not None else atspi_call
        )
        self._window_lister: Callable[[], Any] = (
            window_lister if window_lister is not None else list_windows
        )

    def click(self, target: ArticleTarget) -> ClickResult:
        """按卡片标题定位 button 节点并 press（不要求窗口焦点）。"""

        title = str(target.title or "").strip()
        if not title:
            # name_contains="" 会命中第一个 button；拒绝空标题防误点。
            raise RuntimeError("文章卡片标题为空，无法按 AT-SPI press 定位，拒绝点击")

        handle = int(target.home_window_handle)
        frame_name = self._resolve_frame_name(handle)
        result = (
            self._bridge(
                "press",
                {
                    "frame": frame_name,
                    "role": CARD_ROLE,
                    "name_contains": title,
                },
            )
            or {}
        )
        if not result.get("pressed"):
            raise self._miss_error(frame_name, title, result)
        return ClickResult(
            method="atspi_press",
            target_handle=handle,
            click_x=int(target.click_x),
            click_y=int(target.click_y),
        )

    def click_point(
        self,
        home_window_handle: int,
        click_x: int,
        click_y: int,
    ) -> ClickResult:
        raise RuntimeError(
            "Linux 不支持坐标点击 click_point：请按卡片标题走 click(target) "
            "（AT-SPI press 定位）；Linux 主页树无“余下 N 篇”入口（V9），"
            "该坐标路径在 Linux 不应触发"
        )

    def _resolve_frame_name(self, handle: int) -> str:
        """xid(int) → 窗口标题（AT-SPI frame 名按标题精确匹配）。"""

        for window in self._window_lister() or []:
            xid = getattr(window, "xid", "") or ""
            try:
                if int(xid, 16) == handle:
                    return str(getattr(window, "title", "") or "")
            except (TypeError, ValueError):
                continue
        raise RuntimeError(
            f"主页窗口已不存在（handle={handle}）；请重新打开公众号主页窗口"
        )

    def _miss_error(
        self,
        frame_name: str,
        title: str,
        result: dict,
    ) -> RuntimeError:
        matched = result.get("matched")
        if matched:
            detail = f"节点已匹配（{matched!r}）但 press 动作被拒绝"
        else:
            detail = "未匹配到标题对应的 button 节点"
        try:
            tree = self._bridge(
                "dump-tree",
                {"frame": frame_name, "max_depth": DIAG_MAX_DEPTH},
            )
            summary = dump_summary(tree)
        except Exception as dump_error:
            summary = f"树抓取失败：{dump_error}"
        return RuntimeError(
            f"AT-SPI 点击失败：{detail}（title={title!r}）；树摘要：{summary}"
        )