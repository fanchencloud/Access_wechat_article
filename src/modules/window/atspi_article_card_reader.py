"""Linux AT-SPI 文章卡片 reader：V9 结构树 → 项目侧纯函数解析 → ArticleTarget。

树经 bridge("dump-tree") 取回（dict 形态），解析全在项目侧纯函数
（parse_card_tree 等，可单测）；gi 交互全在 bridge 层（独立脚本）。
卡片定位模式以 V9 dump 样例钉死：日期组 section → paragraph(日期) + button(卡片，
name 为「标题 阅读 N 赞 N」，数字间为 U+2006/U+2004/U+2005 特殊空格）。
"""
from __future__ import annotations

import hashlib
import logging
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any

from src.domain.models import ArticleTarget
from src.modules.window.article_card_reader import (
    ArticleViewportObservation,
    display_article_title,
)
from src.modules.window.article_date_filter import normalize_home_date_text
from src.modules.window.linux_atspi_bridge import atspi_call

_LOGGER = logging.getLogger(__name__)

# V9 实测日期段落位于深度 13–14（Windows 版 12 不够）。
DEFAULT_MAX_DEPTH = 14

CARD_METRIC_RE = re.compile(
    r"^(?P<title>.+?)\s*阅读[    \s]*(?P<read>\d+)"
    r"[   \s]*赞[    \s]*(?P<like>\d+)[   \s]*$"
)
LOADING_MARKER = "正在加载"
REOPEN_GUIDANCE = (
    "公众号主页控件树不可读：请关闭并重新打开该窗口"
    "（无障碍开关可能刚开启，旧页面不会生成控件树）。"
)
DRIFT_DUMP_SUMMARY_NODES = 30


@dataclass(frozen=True, slots=True)
class AtspiCard:
    title: str
    read_count: int
    like_count: int
    rect: tuple[int, int, int, int]
    date_text: str = ""
    date_rect: tuple[int, int, int, int] | None = None


def iter_dict_nodes(node: dict[str, Any]) -> Iterator[dict[str, Any]]:
    yield node
    for child in node.get("children") or []:
        yield from iter_dict_nodes(child)


def node_text(node: dict[str, Any]) -> str:
    """文本优先 name，空则取 Text 接口内容（V9：日期段落 name 为空）。"""
    text = str(node.get("text") or "").strip()
    if text:
        return text
    return str(node.get("name") or "").strip()


def first_static_text(node: dict[str, Any]) -> str:
    """回退：节点自身文本为空时取子树首个 static 后代文本。

    真实 Linux 树（2026-12-20 E2E 实证）日期段落自身 text/name 均为空，
    日期原文（"星期五"/"12月12日"）挂在 static 子节点；Windows 快照则把
    日期直接放在段落自身。两种形态都要能读到日期。
    """
    for descendant in iter_dict_nodes(node):
        if descendant is node:
            continue
        if descendant.get("role") == "static":
            text = node_text(descendant)
            if text:
                return text
    return ""


def has_document_web(tree: dict[str, Any]) -> bool:
    return any(node.get("role") == "document web" for node in iter_dict_nodes(tree))


def dump_summary(tree: dict[str, Any], limit: int = DRIFT_DUMP_SUMMARY_NODES) -> str:
    parts: list[str] = []
    for index, node in enumerate(iter_dict_nodes(tree)):
        if index >= limit:
            parts.append("...")
            break
        parts.append(f"{node.get('role')}:{str(node.get('name') or '')[:24]}")
    return " | ".join(parts)


def parse_card_tree(tree: dict[str, Any]) -> list[AtspiCard]:
    """遍历日期组 section：paragraph 记当前日期，button 命中卡片模式即成卡。"""
    cards: list[AtspiCard] = []
    for node in iter_dict_nodes(tree):
        if node.get("role") != "section":
            continue
        current_date = ""
        current_date_rect: tuple[int, int, int, int] | None = None
        for child in node.get("children") or []:
            role = child.get("role")
            if role == "paragraph":
                current_date = node_text(child) or first_static_text(child)
                current_date_rect = tuple(
                    int(value) for value in (child.get("rect") or ())
                ) or None
            elif role == "button":
                match = CARD_METRIC_RE.match(str(child.get("name") or "").strip())
                if not match:
                    continue
                rect = tuple(int(value) for value in (child.get("rect") or ()))
                cards.append(
                    AtspiCard(
                        title=display_article_title(match.group("title")),
                        read_count=int(match.group("read")),
                        like_count=int(match.group("like")),
                        rect=rect,
                        date_text=current_date,
                        date_rect=current_date_rect,
                    )
                )
    return cards


def count_drifted_cards(tree: dict[str, Any]) -> int:
    """name 含『阅读』但不匹配卡片模式（名称漂移）的 button 数（Review Focus #5）。"""
    drifted = 0
    for node in iter_dict_nodes(tree):
        if node.get("role") != "button":
            continue
        name = str(node.get("name") or "")
        if "阅读" in name and not CARD_METRIC_RE.match(name.strip()):
            drifted += 1
    return drifted


def viewport_loading(tree: dict[str, Any]) -> bool:
    return any(
        LOADING_MARKER in node_text(node)
        for node in iter_dict_nodes(tree)
        if node.get("role") == "static"
    )


class AtspiArticleCardReader:
    """零参可构造；bridge/trace_store 关键字注入（factory 零参构造，见
    window_runtime_factory.py:56）。"""

    def __init__(
        self,
        *,
        bridge: Callable[..., Any] | None = None,
        trace_store: Any | None = None,
        max_depth: int = DEFAULT_MAX_DEPTH,
    ) -> None:
        self._bridge: Callable[..., Any] = bridge if bridge is not None else atspi_call
        self._trace_store = trace_store
        self._max_depth = max(1, int(max_depth))

    def read(self, home_window: Any, *, account_name: str = "") -> list[ArticleTarget]:
        return list(
            self.read_viewport(home_window, account_name=account_name).targets
        )

    def read_viewport(
        self, home_window: Any, *, account_name: str = ""
    ) -> ArticleViewportObservation:
        frame_name = (
            getattr(home_window, "frame_name", "") or getattr(home_window, "title", "")
        )
        tree = self._bridge(
            "dump-tree", {"frame": frame_name, "max_depth": self._max_depth}
        )
        if not isinstance(tree, dict) or not has_document_web(tree):
            self._trace_event({"type": "atspi-empty-tree", "frame": frame_name})
            raise RuntimeError(REOPEN_GUIDANCE)
        drifted = count_drifted_cards(tree)
        if drifted:
            self._trace_event(
                {
                    "type": "atspi-card-name-drift",
                    "frame": frame_name,
                    "drifted": drifted,
                    "dump": dump_summary(tree),
                }
            )
        cards = parse_card_tree(tree)
        handle = int(getattr(home_window, "handle", 0) or 0)
        targets = [
            _to_target(card, account_name=account_name, handle=handle)
            for card in cards
        ]
        # V10/V2 结论：树不含视口滚动位置，签名反映懒加载增长而非视口变化。
        signature = tuple(card.title for card in cards)
        return ArticleViewportObservation(
            targets=tuple(targets),
            visible_signature=signature,
            loading=viewport_loading(tree),
            range_count=0,
            decisions=(),
        )

    def _trace_event(self, event: dict[str, Any]) -> None:
        if self._trace_store is None:
            return
        try:
            self._trace_store.append_event(event)
        except Exception:
            _LOGGER.warning("window_diagnostic_trace_store 写入失败", exc_info=True)


def _to_ltrb(rect: tuple[int, int, int, int] | None) -> tuple[int, int, int, int] | None:
    """AT-SPI 原生 (x, y, w, h) → 项目标准 (left, top, right, bottom)。

    ArticleTarget 的 rect 字段全项目按 ltrb 消费（home_scan_service._valid_rect
    要求 right>left 且 bottom>top；huey 服务 _rect_from_value 同）。原生格式
    直传时屏幕 x 坐标远大于宽，会被整体判无效（2026-12-20 E2E 实证）。
    AtspiCard.rect 本身保持原生形态（点击坐标/指纹/诊断工具在用）。
    """
    if not rect:
        return None
    x, y, width, height = (int(value) for value in rect)
    return (x, y, x + width, y + height)


def _to_target(
    card: AtspiCard, *, account_name: str, handle: int
) -> ArticleTarget:
    click_x = card.rect[0] + card.rect[2] // 2
    click_y = card.rect[1] + card.rect[3] // 2
    published = normalize_home_date_text(card.date_text) if card.date_text else None
    return ArticleTarget(
        account_name=account_name,
        title=card.title,
        click_x=click_x,
        click_y=click_y,
        home_window_handle=handle,
        fingerprint=hashlib.md5(
            f"{card.title}:{card.rect}".encode("utf-8")
        ).hexdigest(),
        date_text=card.date_text,
        published_date=published.isoformat() if published else "",
        date_rect=_to_ltrb(card.date_rect),
        title_rect=_to_ltrb(card.rect),
        metric_text=f"阅读 {card.read_count} 赞 {card.like_count}",
        metric_rect=_to_ltrb(card.rect),
        raw_title=card.title,
    )