"""Linux AT-SPI 公众号主页 reader：头部节点名 → 公众号名称。

名称候选与过滤复用 Windows 版 _is_account_name（INVALID 名单、标题/日期排除），
保证两平台判定语义一致。
"""
from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

from src.modules.window.atspi_article_card_reader import (
    REOPEN_GUIDANCE,
    has_document_web,
    iter_dict_nodes,
    node_text,
)
from src.modules.window.linux_atspi_bridge import atspi_call
from src.modules.window.wechat_home_reader import WechatHomeInfo, _is_account_name

_NAME_ROLES = frozenset({"section", "static", "paragraph"})


def _clean_name(value: str) -> str:
    cleaned = str(value or "").replace("￼", "")
    return " ".join(cleaned.split()).strip()


class AtspiHomeReader:
    """零参可构造；bridge 关键字注入。"""

    def __init__(self, *, bridge: Callable[..., Any] | None = None) -> None:
        self._bridge: Callable[..., Any] = bridge if bridge is not None else atspi_call

    def read(self, home_window: Any) -> WechatHomeInfo:
        frame_name = (
            getattr(home_window, "frame_name", "") or getattr(home_window, "title", "")
        )
        tree = self._bridge("dump-tree", {"frame": frame_name, "max_depth": 14})
        if not isinstance(tree, dict) or not has_document_web(tree):
            raise RuntimeError(REOPEN_GUIDANCE)
        candidates = [
            cleaned
            for node in iter_dict_nodes(tree)
            if node.get("role") in _NAME_ROLES
            for cleaned in [_clean_name(node_text(node))]
            if cleaned
        ]
        account_name = next(
            (item for item in candidates if _is_account_name(item)), ""
        )
        if not account_name:
            raise RuntimeError("未从公众号主页读取到有效公众号名称")
        document_text = "\n".join(
            node_text(node)
            for node in iter_dict_nodes(tree)
            if node.get("role") in ("static", "paragraph") and node_text(node)
        )
        return WechatHomeInfo(account_name=account_name, document_text=document_text)