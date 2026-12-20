"""Linux AT-SPI 文档 reader：文章窗口标题读取。

标题经 bridge("document-title") op 取回（独立脚本内定位 frame 的
document web 节点名）；空标题视为控件树不可读，给重开窗口指引。
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from src.modules.window.atspi_article_card_reader import REOPEN_GUIDANCE
from src.modules.window.linux_atspi_bridge import atspi_call


class AtspiDocumentReader:
    """零参可构造；bridge 关键字注入。"""

    def __init__(self, *, bridge: Callable[..., Any] | None = None) -> None:
        self._bridge: Callable[..., Any] = bridge if bridge is not None else atspi_call

    def read_title(self, home_window: Any) -> str:
        frame_name = (
            getattr(home_window, "frame_name", "") or getattr(home_window, "title", "")
        )
        result = self._bridge("document-title", {"frame": frame_name})
        title = str((result or {}).get("title") or "").strip()
        if not title:
            raise RuntimeError(REOPEN_GUIDANCE)
        return title