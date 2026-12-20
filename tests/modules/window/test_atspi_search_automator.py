"""Task 14：Linux 搜一搜自动化（AtspiSearchAutomator）。

Task 13 直播结论钉死实现路径（brief 草图按 V1/V3 未定时写 insert-text/press，
已被推翻）：
- V1：搜一搜 entry 的 Atspi 文本接口静默无效 → 文本输入走 xdotool 键盘合成
  （坐标点击 entry 获焦 + ctrl+a + type + Return）。
- G2 点击：搜一搜窗口所有 button 的 Atspi actions 为空、press 无效 → 账号
  结果走 xdotool 坐标点击（AT-SPI 取实时 rect → mousemove+click）。
- V3：Ctrl+F 能唤起/置顶/关闭态重开搜一搜 → 搜一搜缺席时向主窗口发 Ctrl+F。
- V8：无需重启微信。

假 bridge 记录 (op, args) 并返回搜一搜树；假 runner 记录 xdotool 命令；
假 finder/window_lister/exe_prober/clock 控制轮询与窗口定位。
"""
from __future__ import annotations

from src.modules.window.atspi_search_automator import AtspiSearchAutomator
from src.modules.window.linux_home_window_finder import LinuxHomeWindow
from src.modules.window.linux_x11 import X11Window

WECHAT_APPEXE_MARKER = "WeChatAppEx"

MAIN_XID = "0x100"
MAIN_PID = 1000
SEARCH_XID = "0x200"
SEARCH_PID = 2000

EXE_MAP = {
    MAIN_PID: "/opt/wechat/wechat",
    SEARCH_PID: "/opt/wechat/programs/WeChatAppEx",
}

# 搜一搜窗口树（frame "微信" → document web → entry / 搜索按钮 / 账号结果按钮）。
# rect 为 spike 实测屏幕坐标；账号结果按钮以 "账号描述" 为特征（区别于文章结果）。
FAKE_SEARCH_TREE = {
    "role": "frame",
    "name": "微信",
    "text": "",
    "actions": [],
    "rect": [],
    "children": [
        {
            "role": "document web",
            "name": "lhktzb - 搜一搜",
            "text": "",
            "actions": [],
            "rect": [],
            "children": [
                {
                    "role": "entry",
                    "name": "",
                    "text": "",
                    "actions": [],
                    "rect": [746, 266, 371, 37],
                    "children": [],
                },
                {
                    "role": "button",
                    "name": "搜索",
                    "text": "",
                    "actions": [],
                    "rect": [1651, 240, 69, 28],
                    "children": [],
                },
                {
                    "role": "button",
                    "name": "走进老河口统战 公众号 账号描述: 通过发挥新媒体传播优势",
                    "text": "",
                    "actions": [],
                    "rect": [1304, 388, 406, 87],
                    "children": [],
                },
            ],
        }
    ],
}

# 无账号结果的搜一搜树（只有 entry + 搜索按钮）。
FAKE_SEARCH_TREE_NO_RESULT = {
    "role": "frame",
    "name": "微信",
    "text": "",
    "actions": [],
    "rect": [],
    "children": [
        {
            "role": "document web",
            "name": "xyz - 搜一搜",
            "text": "",
            "actions": [],
            "rect": [],
            "children": [
                {
                    "role": "entry",
                    "name": "",
                    "text": "",
                    "actions": [],
                    "rect": [746, 266, 371, 37],
                    "children": [],
                },
                {
                    "role": "button",
                    "name": "搜索",
                    "text": "",
                    "actions": [],
                    "rect": [1651, 240, 69, 28],
                    "children": [],
                },
            ],
        }
    ],
}

HOME_WINDOW = LinuxHomeWindow(
    xid="0x300",
    title="公众号",
    pid=3000,
    rect=(0, 0, 800, 600),
    frame_name="公众号",
)

# entry 中心 (746+371//2, 266+37//2) = (931, 284)
# 账号按钮中心 (1304+406//2, 388+87//2) = (1507, 431)


class FakeBridge:
    """记录 (op, args)；dump-tree 返回可编排的搜一搜树。"""

    def __init__(self, *, search_tree=None):
        self.calls: list[tuple[str, dict]] = []
        self._search_tree = search_tree if search_tree is not None else FAKE_SEARCH_TREE

    def __call__(self, op: str, args: dict | None = None, **kwargs) -> object:
        self.calls.append((op, dict(args or {})))
        if op == "dump-tree":
            return dict(self._search_tree)
        if op == "exists":
            return {"found": True}
        if op == "app-list":
            return [
                {
                    "name": "WeChatAppEx",
                    "frames": [
                        {"name": "微信", "document_title": "lhktzb - 搜一搜"}
                    ],
                }
            ]
        raise AssertionError(f"未预期的 bridge op：{op}")

    @property
    def dump_calls(self) -> list[dict]:
        return [args for op, args in self.calls if op == "dump-tree"]


class FakeRunner:
    def __init__(self) -> None:
        self.commands: list[list[str]] = []

    def __call__(self, argv) -> str:
        self.commands.append(list(argv))
        return ""

    def key_sequence(self) -> list[list[str]]:
        return [c for c in self.commands if len(c) >= 3 and c[0] == "xdotool" and c[1] == "key"]

    def has_key(self, key: str) -> bool:
        return any(c[-1] == key for c in self.key_sequence())

    def has_type_with(self, text: str) -> bool:
        return any(
            len(c) >= 3 and c[0] == "xdotool" and c[1] == "type" and text in c[-1]
            for c in self.commands
        )

    def has_activate(self, xid: str) -> bool:
        return any(
            c == ["xdotool", "windowactivate", xid] for c in self.commands
        )

    def has_click_at(self, x: int, y: int) -> bool:
        move = ["xdotool", "mousemove", str(x), str(y)]
        return any(
            i + 1 < len(self.commands)
            and self.commands[i] == move
            and self.commands[i + 1] == ["xdotool", "click", "1"]
            for i in range(len(self.commands))
        )


class FakeFinder:
    """模拟 find_wechat_home_window：可编排返回主页窗口或 None。"""

    def __init__(self, result=None, *, raises: bool = False):
        self._result = result
        self._raises = raises
        self.calls = 0

    def __call__(self, **kwargs) -> LinuxHomeWindow | None:
        self.calls += 1
        if self._raises:
            from src.modules.window.linux_home_window_finder import (
                LinuxHomeWindowFindTimeout,
            )

            raise LinuxHomeWindowFindTimeout("查找微信主页窗口超时")
        return self._result


class FakeWindowLister:
    """按调用序返回窗口列表（phases 耗尽后保持最后一相）。"""

    def __init__(self, phases: list[list[X11Window]]):
        self._phases = phases
        self._n = 0

    def __call__(self) -> list[X11Window]:
        phase = self._phases[min(self._n, len(self._phases) - 1)]
        self._n += 1
        return list(phase)


class FakeClock:
    """monotonic 每次调用步进 step；sleep 空转。控制轮询超时。"""

    def __init__(self, step: float = 2.0):
        self._t = 0.0
        self._step = step

    def monotonic(self) -> float:
        self._t += self._step
        return self._t

    def sleep(self, _seconds: float) -> None:
        return None


MAIN_WINDOW = X11Window(xid=MAIN_XID, title="微信", pid=MAIN_PID, width=984, height=650)
SEARCH_WINDOW = X11Window(
    xid=SEARCH_XID, title="微信", pid=SEARCH_PID, width=724, height=662
)


def make_automator(
    bridge: FakeBridge,
    runner: FakeRunner,
    *,
    windows: list[X11Window] | None = None,
    finder=None,
    clock: FakeClock | None = None,
    timeout: float = 3.0,
) -> AtspiSearchAutomator:
    clock = clock or FakeClock()
    return AtspiSearchAutomator(
        search_window_timeout_seconds=timeout,
        bridge=bridge,
        runner=runner,
        window_lister=FakeWindowLister(
            [windows] if windows is not None else [[MAIN_WINDOW, SEARCH_WINDOW]]
        ),
        exe_prober=lambda pid: EXE_MAP.get(pid, ""),
        finder=finder if finder is not None else FakeFinder(HOME_WINDOW),
        sleep=clock.sleep,
        monotonic=clock.monotonic,
    )


def test_open_account_happy_path_uses_xdotool_sequence():
    """搜一搜已开：坐标点击 entry 获焦 → ctrl+a → type → Return → 坐标点击账号结果 → 主页窗口。"""
    bridge = FakeBridge()
    runner = FakeRunner()
    automator = make_automator(bridge, runner)

    result = automator.open_official_account("lhktzb")

    assert result == HOME_WINDOW
    # V1：坐标点击 entry 中心获焦（而非 insert-text op）。
    assert runner.has_click_at(931, 284)
    assert runner.has_key("ctrl+a")
    assert runner.has_type_with("lhktzb")
    assert runner.has_key("Return")
    # G2 点击：坐标点击账号结果按钮中心（而非 press op）。
    assert runner.has_click_at(1507, 431)
    # 搜一搜已存在，不应发 Ctrl+F 唤起。
    assert not runner.has_key("ctrl+f")


def test_open_account_invokes_ctrl_f_then_guides_when_search_window_never_appears(
    caplog,
):
    """搜一搜缺席：向主窗口发 Ctrl+F 唤起；仍不出现 → None + 手动打开指引。"""
    bridge = FakeBridge()
    runner = FakeRunner()
    # window_lister 始终只返回主窗口（搜一搜永不出现）。
    automator = make_automator(bridge, runner, windows=[MAIN_WINDOW])

    with caplog.at_level("WARNING"):
        result = automator.open_official_account("lhktzb")

    assert result is None
    # V3：向主窗口（非 WeChatAppEx 的 "微信" 窗口）发 Ctrl+F。
    assert runner.has_activate(MAIN_XID)
    assert runner.has_key("ctrl+f")
    # 失败指引：提示用户手动打开搜一搜。
    assert "手动打开搜一搜" in caplog.text


def test_open_account_returns_none_with_guidance_when_no_account_result():
    """搜索后无账号结果按钮 → None + 指引（不点击、不返回主页窗口）。"""
    bridge = FakeBridge(search_tree=FAKE_SEARCH_TREE_NO_RESULT)
    runner = FakeRunner()
    automator = make_automator(bridge, runner)

    result = automator.open_official_account("不存在xyz")

    assert result is None
    # 仍尝试了输入与搜索（坐标点击 entry + type + Return）。
    assert runner.has_type_with("不存在xyz")
    assert runner.has_key("Return")
    # 但没有账号结果可点（不应点击账号按钮中心）。
    assert not runner.has_click_at(1507, 431)


def test_open_account_invokes_ctrl_f_and_opens_when_search_appears():
    """搜一搜未开：向主窗口发 Ctrl+F 后搜一搜出现 → 全序列成功（V3 成功路径）。"""
    bridge = FakeBridge()
    runner = FakeRunner()
    clock = FakeClock()
    # 第一相只有主窗口（搜一搜未开）；Ctrl+F 唤起后第二相含搜一搜窗口。
    automator = AtspiSearchAutomator(
        search_window_timeout_seconds=3.0,
        bridge=bridge,
        runner=runner,
        window_lister=FakeWindowLister([[MAIN_WINDOW], [MAIN_WINDOW, SEARCH_WINDOW]]),
        exe_prober=lambda pid: EXE_MAP.get(pid, ""),
        finder=FakeFinder(HOME_WINDOW),
        sleep=clock.sleep,
        monotonic=clock.monotonic,
    )

    result = automator.open_official_account("lhktzb")

    assert result == HOME_WINDOW
    # V3 成功路径：向主窗口发 Ctrl+F 唤起，搜一搜随后出现。
    assert runner.has_activate(MAIN_XID)
    assert runner.has_key("ctrl+f")
    # 后续 V1 序列：坐标点击 entry 获焦 + type + Return。
    assert runner.has_click_at(931, 284)
    assert runner.has_type_with("lhktzb")
    assert runner.has_key("Return")