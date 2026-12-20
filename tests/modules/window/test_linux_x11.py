"""linux_x11：xwininfo -root -tree 样本文本解析 + /proc exe 读取。"""
from __future__ import annotations

import os
import sys

import pytest

from src.modules.window.linux_x11 import parse_xwininfo_tree, window_process_exe

SAMPLE = """xwininfo: Window id: 0x55 (the root window)
  Root window id: 0x55 (the root window)
  0x1600011 "微信": ("wechat" "wechat")  984x650+780+163  +780+163
  0x180003a "公众号": ()  600x800+660+156  +660+156
  0x1a00003 "WeChatAppEx": ("WeChatAppEx" "WeChatAppEx")  200x200+0+0  +0+0
      0x1a00004 "子窗口": ("WeChatAppEx" "WeChatAppEx")  724x662+724+180  +724+180
"""


def test_parse_xwininfo_tree() -> None:
    by_xid = {w.xid: w for w in parse_xwininfo_tree(SAMPLE)}
    assert by_xid["0x1600011"].title == "微信"
    assert (by_xid["0x1600011"].width, by_xid["0x1600011"].height) == (984, 650)
    child = by_xid["0x1a00004"]
    assert (child.width, child.height) == (724, 662)
    assert child.pid is None


@pytest.mark.skipif(sys.platform != "linux", reason="/proc 仅 Linux 存在")
def test_window_process_exe_self() -> None:
    assert window_process_exe(os.getpid()) != ""


def test_window_process_exe_missing_pid() -> None:
    # Windows 上 /proc 读取同样失败返回 ""，两平台语义一致（缺进程 → 空串）。
    assert window_process_exe(999999999) == ""