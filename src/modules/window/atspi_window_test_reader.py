"""Linux 窗口测试 reader（诊断快照，方法面对齐 UiaWindowTestReader）。

复用 Task 8 的 V9 树解析纯函数（parse_card_tree/viewport_loading/
iter_dict_nodes/has_document_web），产出诊断端消费的
UiaWindowTestSnapshot/UiaWindowTestDateSnapshot 结构。

口径说明：AT-SPI dump 树是当前已物化子树（懒加载卡片滚动后才入树），
卡片 rect 一律视为可视；Linux 无 UIA runtime id → runtime_id=()。
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from src.modules.window.article_date_filter import normalize_home_date_text
from src.modules.window.atspi_article_card_reader import (
    DEFAULT_MAX_DEPTH,
    AtspiCard,
    has_document_web,
    iter_dict_nodes,
    parse_card_tree,
    viewport_loading,
)
from src.modules.window.linux_atspi_bridge import atspi_call
from src.modules.window.uia_window_test_reader import (
    UiaWindowTestArticleCard,
    UiaWindowTestDateGroup,
    UiaWindowTestDateGroupHeader,
    UiaWindowTestDateSnapshot,
    UiaWindowTestSnapshot,
)

Rect = tuple[int, int, int, int]


class AtspiWindowTestReader:
    """工厂 create_window_test_reader() 零参构造；bridge 为测试注入点。"""

    def __init__(
        self,
        *,
        bridge: Callable[..., Any] | None = None,
        max_depth: int = DEFAULT_MAX_DEPTH,
    ) -> None:
        self._bridge: Callable[..., Any] = (
            bridge if bridge is not None else atspi_call
        )
        self._max_depth = max(1, int(max_depth))

    def read(self, home_window: Any) -> UiaWindowTestSnapshot:
        frame_name, viewport, tree = self._resolve(home_window)
        if not tree or not has_document_web(tree):
            return UiaWindowTestSnapshot((), (), (), viewport)
        cards = parse_card_tree(tree)
        grouped = _group_cards(cards)
        all_cards = tuple(_to_card(card) for card in cards)
        visible_cards = tuple(
            card for card in all_cards if card.visible_rect is not None
        )
        return UiaWindowTestSnapshot(
            groups=tuple(_to_group(group) for group in grouped),
            all_cards=all_cards,
            visible_cards=visible_cards,
            content_viewport=viewport,
            node_count=len(list(iter_dict_nodes(tree))),
            loading=viewport_loading(tree),
        )

    def read_date_groups(self, home_window: Any) -> UiaWindowTestDateSnapshot:
        frame_name, viewport, tree = self._resolve(home_window)
        if not tree or not has_document_web(tree):
            return UiaWindowTestDateSnapshot((), (), viewport)
        cards = parse_card_tree(tree)
        headers = tuple(
            _to_header(group) for group in _group_cards(cards)
        )
        return UiaWindowTestDateSnapshot(
            groups=headers,
            visible_groups=tuple(
                header for header in headers if header.visible_rect is not None
            ),
            content_viewport=viewport,
            node_count=len(list(iter_dict_nodes(tree))),
            loading=viewport_loading(tree),
        )

    def _resolve(self, home_window: Any) -> tuple[str, Rect, dict]:
        frame_name = (
            getattr(home_window, "frame_name", "")
            or getattr(home_window, "title", "")
            or ""
        )
        viewport = tuple(
            int(value) for value in (getattr(home_window, "rect", ()) or ())
        ) or (0, 0, 0, 0)
        tree: dict = {}
        if frame_name:
            try:
                dumped = self._bridge(
                    "dump-tree",
                    {"frame": frame_name, "max_depth": self._max_depth},
                )
            except Exception:
                dumped = None
            tree = dumped if isinstance(dumped, dict) else {}
        return frame_name, viewport, tree


def _group_cards(
    cards: list[AtspiCard],
) -> list[tuple[str, Rect | None, list[AtspiCard]]]:
    """按 date_text 连续分组（保持树顺序）；组 rect 取卡片包围盒。"""

    grouped: list[tuple[str, Rect | None, list[AtspiCard]]] = []
    for card in cards:
        if grouped and grouped[-1][0] == card.date_text:
            grouped[-1][2].append(card)
            continue
        grouped.append((card.date_text, card.date_rect, [card]))
    return grouped


def _group_rect(cards: list[AtspiCard]) -> Rect:
    left = min(card.rect[0] for card in cards)
    top = min(card.rect[1] for card in cards)
    right = max(card.rect[0] + card.rect[2] for card in cards)
    bottom = max(card.rect[1] + card.rect[3] for card in cards)
    return (left, top, right - left, bottom - top)


def _published_date(date_text: str) -> str:
    if not date_text:
        return ""
    published = normalize_home_date_text(date_text)
    return published.isoformat() if published else ""


def _to_card(card: AtspiCard) -> UiaWindowTestArticleCard:
    rect: Rect = tuple(int(value) for value in card.rect) or (0, 0, 0, 0)
    click_point = (rect[0] + rect[2] // 2, rect[1] + rect[3] // 2)
    return UiaWindowTestArticleCard(
        date_text=card.date_text,
        published_date=_published_date(card.date_text),
        raw_title=card.title,
        title=card.title,
        date_rect=card.date_rect,
        title_rect=rect,
        card_rect=rect,
        # AT-SPI dump 即当前物化子树：树内卡片一律视为可视。
        visible_rect=rect,
        visible_height=rect[3],
        click_point=click_point,
    )


def _to_group(group: tuple[str, Rect | None, list[AtspiCard]]) -> UiaWindowTestDateGroup:
    date_text, date_rect, cards = group
    return UiaWindowTestDateGroup(
        date_text=date_text,
        published_date=_published_date(date_text),
        date_rect=date_rect,
        group_rect=_group_rect(cards),
        cards=tuple(_to_card(card) for card in cards),
    )


def _to_header(group: tuple[str, Rect | None, list[AtspiCard]]) -> UiaWindowTestDateGroupHeader:
    date_text, date_rect, cards = group
    group_rect = _group_rect(cards)
    return UiaWindowTestDateGroupHeader(
        date_text=date_text,
        published_date=_published_date(date_text),
        date_rect=date_rect,
        group_rect=group_rect,
        visible_rect=group_rect,
        runtime_id=(),
    )