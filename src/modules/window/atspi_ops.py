#!/usr/bin/env python3
"""AT-SPI 操作独立脚本（用 /usr/bin/python3 运行）。

约束：仅 stdlib + gi，gi 延迟导入（只在 live 适配函数内触碰）；禁止导入项目模块。
CLI：`python3 atspi_ops.py <op> '<json-args>'` → stdout 单行 JSON；
错误 → stderr + 退出码非 0。
纯函数（iter_nodes/serialize_node/find_first）不依赖 gi，venv（无 gi）内
pytest 可直接导入测试；live 适配（_LiveNode 与 _op_*）才导入 gi。
"""
from __future__ import annotations

import json
import subprocess
import sys
from typing import Any

# AT-SPI app 名（直播观察为 'WeChatAppEx'）。"exe 路径含 RadiumWMPF" 的判据
# 用在 X11 侧（linux_x11.window_process_exe + Task 7 finder），两者互相印证。
APP_NAME_HINT = "wechatappex"


# ---------- 纯函数（不依赖 gi，可测） ----------

def iter_nodes(node: Any) -> Any:
    yield node
    for child in getattr(node, "children", None) or []:
        yield from iter_nodes(child)


def serialize_node(node: Any, max_depth: int = 12, depth: int = 0) -> dict[str, Any]:
    children: list[dict[str, Any]] = []
    if depth < max_depth:
        for child in getattr(node, "children", None) or []:
            children.append(serialize_node(child, max_depth, depth + 1))
    return {
        "role": getattr(node, "role", "") or "",
        "name": getattr(node, "name", "") or "",
        "text": getattr(node, "text", "") or "",
        "rect": [int(value) for value in (getattr(node, "rect", ()) or ())],
        "actions": [str(action) for action in (getattr(node, "actions", []) or [])],
        "children": children,
    }


def find_first(node: Any, role: str | None = None, name_contains: str | None = None) -> Any:
    for candidate in iter_nodes(node):
        if role is not None and (getattr(candidate, "role", "") or "") != role:
            continue
        if name_contains is not None:
            if name_contains not in (getattr(candidate, "name", "") or ""):
                continue
        return candidate
    return None


# ---------- live 适配（gi 延迟导入） ----------

def _atspi() -> Any:
    import gi

    gi.require_version("Atspi", "2.0")
    from gi.repository import Atspi

    return Atspi


class _LiveNode:
    """把 gi Atspi 节点包装成纯函数期望的 duck-typed 视图。"""

    def __init__(self, node: Any) -> None:
        self._node = node

    @property
    def role(self) -> str:
        try:
            return self._node.get_role_name() or ""
        except Exception:
            return ""

    @property
    def name(self) -> str:
        try:
            return self._node.get_name() or ""
        except Exception:
            return ""

    @property
    def text(self) -> str:
        # 部分节点（如日期段落）name 为空，文本走 Text 接口（V9 观察）。
        try:
            return (self._node.get_text_iface().get_text(0, -1) or "").strip()
        except Exception:
            return ""

    @property
    def rect(self) -> tuple:
        try:
            Atspi = _atspi()
            extents = self._node.get_extents(Atspi.CoordType.SCREEN)
            return (extents.x, extents.y, extents.width, extents.height)
        except Exception:
            return ()

    @property
    def actions(self) -> list:
        try:
            return [
                self._node.get_localized_action_name(index)
                for index in range(self._node.get_n_actions())
            ]
        except Exception:
            return []

    @property
    def children(self) -> list:
        out = []
        try:
            for index in range(self._node.get_child_count()):
                child = self._node.get_child_at_index(index)
                if child is not None:
                    out.append(_LiveNode(child))
        except Exception:
            pass
        return out


def _find_wechat_apps() -> list:
    Atspi = _atspi()
    desktop = Atspi.get_desktop(0)
    apps = []
    for index in range(desktop.get_child_count()):
        app = desktop.get_child_at_index(index)
        if app is None:
            continue
        if APP_NAME_HINT in (app.get_name() or "").lower():
            apps.append(app)
    return apps


def _find_frame(app: Any, frame_name: str) -> Any:
    for index in range(app.get_child_count()):
        frame = app.get_child_at_index(index)
        if frame is not None and (frame.get_name() or "") == frame_name:
            return frame
    return None


def _frame_node(frame_name: str) -> _LiveNode:
    for app in _find_wechat_apps():
        frame = _find_frame(app, frame_name)
        if frame is not None:
            return _LiveNode(frame)
    raise RuntimeError(f"未找到 WeChatAppEx frame：{frame_name}")


def _document_title_of(frame: Any) -> str:
    def walk(node: Any, depth: int) -> str | None:
        if node is None or depth > 8:
            return None
        if node.get_role_name() == "document web":
            return node.get_name() or ""
        for index in range(node.get_child_count()):
            hit = walk(node.get_child_at_index(index), depth + 1)
            if hit is not None:
                return hit
        return None

    return walk(frame, 0) or ""


# ---------- op 实现 ----------

def _op_app_list(_args: dict) -> Any:
    out = []
    for app in _find_wechat_apps():
        frames = []
        for index in range(app.get_child_count()):
            frame = app.get_child_at_index(index)
            if frame is None:
                continue
            frames.append(
                {
                    "name": frame.get_name() or "",
                    "document_title": _document_title_of(frame),
                }
            )
        out.append({"name": app.get_name() or "", "frames": frames})
    return out


def _op_dump_tree(args: dict) -> Any:
    return serialize_node(_frame_node(args["frame"]), max_depth=int(args.get("max_depth", 12)))


def _op_exists(args: dict) -> Any:
    node = _frame_node(args["frame"])
    found = find_first(
        node, role=args.get("role"), name_contains=args.get("name_contains")
    )
    return {"found": found is not None}


def _op_press(args: dict) -> Any:
    node = _frame_node(args["frame"])
    match = find_first(node, role=args.get("role"), name_contains=args.get("name_contains"))
    if match is None:
        return {"pressed": False, "matched": None}
    pressed = bool(match._node.do_action(0))
    return {"pressed": pressed, "matched": match.name}


def _op_insert_text(args: dict) -> Any:
    node = _frame_node(args["frame"])
    match = find_first(node, role=args.get("role"), name_contains=args.get("name_contains"))
    if match is None:
        return {"ok": False}
    try:
        match._node.get_text_iface().set_text(args["text"])
        return {"ok": True}
    except Exception:
        return {"ok": False}


def _op_document_title(args: dict) -> Any:
    for app in _find_wechat_apps():
        frame = _find_frame(app, args["frame"])
        if frame is not None:
            return {"title": _document_title_of(frame)}
    raise RuntimeError(f"未找到 WeChatAppEx frame：{args['frame']}")


def _op_scroll(args: dict) -> Any:
    """V2 结论：Atspi scroll 与滚轮均无效，键盘 Page_Down/Page_Up 有效；
    发键事件需键盘焦点 → 先 xdotool search --name <frame> + windowactivate。"""
    frame_name = args["frame"]
    direction = args.get("direction", "down")
    steps = int(args.get("steps", 1))
    key = "Page_Down" if direction == "down" else "Page_Up"
    found = subprocess.run(
        ["xdotool", "search", "--name", frame_name], capture_output=True, text=True
    )
    xids = found.stdout.split()
    if not xids:
        return {"ok": False, "method": "xdotool-page-key"}
    subprocess.run(["xdotool", "windowactivate", xids[0]], capture_output=True)
    for _ in range(steps):
        subprocess.run(["xdotool", "key", key], capture_output=True)
    return {"ok": True, "method": "xdotool-page-key"}


OPS = {
    "app-list": _op_app_list,
    "dump-tree": _op_dump_tree,
    "exists": _op_exists,
    "press": _op_press,
    "insert-text": _op_insert_text,
    "document-title": _op_document_title,
    "scroll": _op_scroll,
}


def main(argv: list[str]) -> int:
    if len(argv) < 2 or argv[1] not in OPS:
        sys.stderr.write(f"usage: atspi_ops.py <op> [json-args]; ops: {', '.join(OPS)}\n")
        return 2
    try:
        args = json.loads(argv[2]) if len(argv) > 2 else {}
    except json.JSONDecodeError as exc:
        sys.stderr.write(f"json-args 解析失败：{exc}\n")
        return 2
    try:
        result = OPS[argv[1]](args)
    except Exception as exc:
        sys.stderr.write(f"{argv[1]} failed: {exc}\n")
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))