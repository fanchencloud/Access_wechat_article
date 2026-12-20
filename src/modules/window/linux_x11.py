"""xwininfo/xprop 封装：微信窗口 → xid/title/几何/pid → 进程 exe。

XWayland 下 xwininfo/xprop 可用（spec C9）；窗口→进程经 _NET_WM_PID →
/proc/<pid>/exe（含 RadiumWMPF 即 WeChatAppEx）。
"""
from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass, replace

_WINDOW_LINE = re.compile(
    r'^\s*(0x[0-9a-fA-F]+)\s+"(.*?)":\s*\(.*?\)\s+(\d+)x(\d+)\+(-?\d+)\+(-?\d+)'
)
_PID_LINE = re.compile(r"_NET_WM_PID\(CARDINAL\)\s*=\s*(\d+)")


@dataclass(frozen=True)
class X11Window:
    xid: str
    title: str
    pid: int | None
    width: int
    height: int
    # 绝对偏移（xwininfo 首组几何的 +X+Y）；Linux finder 组 rect 用。带默认值，
    # 不破坏既有位置构造。
    x: int = 0
    y: int = 0


def parse_xwininfo_tree(text: str) -> list[X11Window]:
    out: list[X11Window] = []
    for line in text.splitlines():
        match = _WINDOW_LINE.match(line)
        if not match:
            continue
        out.append(
            X11Window(
                xid=match.group(1),
                title=match.group(2),
                pid=None,
                width=int(match.group(3)),
                height=int(match.group(4)),
                x=int(match.group(5)),
                y=int(match.group(6)),
            )
        )
    return out


def list_windows() -> list[X11Window]:
    tree = subprocess.run(
        ["xwininfo", "-root", "-tree"], capture_output=True, text=True, check=True
    )
    enriched: list[X11Window] = []
    for window in parse_xwininfo_tree(tree.stdout):
        pid: int | None = None
        try:
            prop = subprocess.run(
                ["xprop", "-id", window.xid, "_NET_WM_PID"],
                capture_output=True,
                text=True,
            )
            match = _PID_LINE.search(prop.stdout or "")
            if match:
                pid = int(match.group(1))
        except Exception:
            pid = None
        enriched.append(replace(window, pid=pid) if pid is not None else window)
    return enriched


def window_process_exe(pid: int) -> str:
    try:
        return os.readlink(f"/proc/{pid}/exe")
    except OSError:
        return ""