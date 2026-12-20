from __future__ import annotations

from collections import deque
import re
from typing import Any

from src.modules.window.wechat_home_window_finder import rect_to_tuple


DOCUMENT_CONTROL_TYPE = "documentcontrol"
OBJECT_REPLACEMENT_CHARACTER = "\ufffc"
# chrome 层遍历节点上限：剪枝已发现 document 的子树后，真实窗口遍历仅数百
# 节点（bjwrsa 污染窗口实测 140），上限只防病态树。
LIST_MAX_NODES = 5000


def list_wechat_document_controls(root: Any, *, max_depth: int = 14) -> list[Any]:
    """按 BFS 发现顺序收集窗口内全部 DocumentControl（不下钻其子树）。

    微信「搜一搜」窗口复用时行点击会在 UIA 树尾部追加新 webview，新旧
    document 并存（bjwrsa 2026-12-20 复测实证：旧 gh_ 标签与新 bjwrsa
    标签的 IsOffscreen/HasKeyboardFocus/LegacyIAccessible 全部相同，无法
    区分）。网页内容子树可达数千节点，而标签级 document 都挂在窗口
    chrome 层，故发现 document 后不下钻其子树：污染窗口实测 chrome 层
    遍历仅 140 节点即收齐两个 document，逐轮询调用的开销可忽略。
    """
    if root is None:
        return []
    documents: list[Any] = []
    queue: deque[tuple[Any, int]] = deque([(root, 0)])
    seen = 0
    while queue and seen < LIST_MAX_NODES:
        control, depth = queue.popleft()
        seen += 1
        control_type = str(_safe_get(control, "ControlTypeName", "") or "").lower()
        if control_type == DOCUMENT_CONTROL_TYPE:
            documents.append(control)
            continue  # 剪枝：网页内容子树不再下钻（标签级 document 均在 chrome 层）。
        if depth >= max_depth:
            continue
        try:
            children = control.GetChildren()
        except Exception:
            children = []
        queue.extend((child, depth + 1) for child in children or [])
    return documents


def select_active_wechat_document(documents: list[Any]) -> Any | None:
    """从多个候选 document 中选出当前活动者：发现顺序最后的有效 rect 者。

    Win32 z 序实测（bjwrsa 2026-12-20 污染窗口）：树序最后的 document
    宿主 HWND 位于最顶（z 序 0/3），即「树序最后 = 当前可见标签」；旧
    标签 rect 停留在陈旧几何（顶贴窗口顶边、底不达客户区底边），新标签
    rect 与客户区吻合。全部候选无有效 rect 时退回首个（兼容旧行为）。
    """
    if not documents:
        return None
    for document in reversed(documents):
        rect = rect_to_tuple(_safe_get(document, "BoundingRectangle", None))
        if rect[2] > rect[0] and rect[3] > rect[1]:
            return document
    return documents[0]


def find_wechat_document_control(root: Any, *, max_depth: int = 14) -> Any | None:
    """读取窗口当前活动的 document（多 webview 并存时按树序选最后有效者，
    见 select_active_wechat_document；单 document 窗口行为与旧版一致）。"""
    return select_active_wechat_document(
        list_wechat_document_controls(root, max_depth=max_depth)
    )


def read_wechat_document_text(root: Any) -> tuple[Any | None, str]:
    document = find_wechat_document_control(root)
    if document is None:
        return None, ""
    try:
        text = document.GetTextPattern().DocumentRange.GetText(-1)
    except Exception:
        text = ""
    return document, str(text or "")


def document_text_lines(text: str) -> list[str]:
    result: list[str] = []
    for raw_line in str(text or "").splitlines():
        line = raw_line.replace(OBJECT_REPLACEMENT_CHARACTER, "")
        line = re.sub(r"[\u2000-\u200a\u202f\u205f\u3000]+", " ", line)
        line = re.sub(r"\s+", " ", line).strip()
        if line:
            result.append(line)
    return result


def document_bounding_rectangles(document: Any) -> list[tuple[int, int, int, int]]:
    try:
        raw_rectangles = document.GetTextPattern().DocumentRange.GetBoundingRectangles()
    except Exception:
        return []
    result: list[tuple[int, int, int, int]] = []
    for value in raw_rectangles or []:
        rect = rect_to_tuple(value)
        if rect[2] > rect[0] and rect[3] > rect[1]:
            result.append(rect)
    return result


def _safe_get(value: Any, name: str, default: Any) -> Any:
    try:
        return getattr(value, name)
    except Exception:
        return default
