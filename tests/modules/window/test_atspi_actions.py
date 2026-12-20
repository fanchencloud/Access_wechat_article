"""Task 9：Linux 操作层（AtspiArticleClicker / AtspiHomeScroller）。

假 bridge 记录 (op, args) 调用；scroller 激活经注入 runner 记录。
换算与手段按 Task 3 V2/V10 结论钉死：
- Page_Down/Page_Up 键盘为唯一有效滚动手段（滚轮/Atspi scroll 均无效）；
- wheel_steps 与 Page_Down 步数 1:1（spec §6 V2：像素换算仅作诊断参考）；
- 发键需键盘焦点 → 滚动前 guard.activate（xdotool windowactivate，精确 xid）。
"""
from __future__ import annotations

import pytest

from src.domain.models import ArticleTarget
from src.modules.window.atspi_article_clicker import AtspiArticleClicker
from src.modules.window.atspi_home_scroller import AtspiHomeScroller
from src.modules.window.linux_home_window_finder import LinuxHomeWindow
from src.modules.window.linux_x11 import X11Window


XID = "0x1a2b3c"
HANDLE = int(XID, 16)

FAKE_WINDOW = LinuxHomeWindow(
    xid=XID,
    title="公众号",
    pid=4242,
    rect=(0, 0, 800, 600),
    frame_name="公众号",
)

FAKE_X11_WINDOWS = [
    X11Window(xid=XID, title="公众号", pid=4242, width=800, height=600),
]

FAKE_DUMP_TREE = {
    "role": "document web",
    "name": "",
    "text": "",
    "rect": [],
    "actions": [],
    "children": [
        {
            "role": "button",
            "name": "深度解读：Linux 支持 阅读 188 赞 10",
            "text": "",
            "rect": [100, 200, 600, 80],
            "actions": ["press"],
            "children": [],
        }
    ],
}


def make_target(title: str = "深度解读：Linux 支持") -> ArticleTarget:
    return ArticleTarget(
        account_name="测试公众号",
        title=title,
        click_x=400,
        click_y=240,
        home_window_handle=HANDLE,
        fingerprint="fp-1",
    )


class FakeBridge:
    """记录 (op, args)；按 op 返回可编排结果。"""

    def __init__(self, *, press_result=None, scroll_result=None, dump_result=None):
        self.calls: list[tuple[str, dict]] = []
        self._press_result = press_result
        self._scroll_result = scroll_result
        self._dump_result = dump_result

    @property
    def press_calls(self) -> list[dict]:
        return [args for op, args in self.calls if op == "press"]

    @property
    def scroll_calls(self) -> list[dict]:
        return [args for op, args in self.calls if op == "scroll"]

    @property
    def dump_calls(self) -> list[dict]:
        return [args for op, args in self.calls if op == "dump-tree"]

    def __call__(self, op: str, args: dict | None = None, **kwargs) -> object:
        self.calls.append((op, dict(args or {})))
        if op == "press":
            if self._press_result is not None:
                return dict(self._press_result)
            return {"pressed": True, "matched": "深度解读：Linux 支持 阅读 188 赞 10"}
        if op == "scroll":
            if self._scroll_result is not None:
                return dict(self._scroll_result)
            return {"ok": True, "method": "xdotool-page-key"}
        if op == "dump-tree":
            if self._dump_result is not None:
                return dict(self._dump_result)
            return dict(FAKE_DUMP_TREE)
        raise AssertionError(f"未预期的 bridge op：{op}")


class FakeRunner:
    def __init__(self) -> None:
        self.commands: list[list[str]] = []

    def __call__(self, argv) -> str:
        self.commands.append(list(argv))
        return ""


def make_scroller(
    bridge: FakeBridge,
    *,
    wheel_steps: int = 5,
    runner: FakeRunner | None = None,
) -> AtspiHomeScroller:
    return AtspiHomeScroller(
        wheel_steps=wheel_steps,
        activation_wait_seconds=0.0,
        bridge=bridge,
        runner=runner if runner is not None else FakeRunner(),
        sleep=lambda _seconds: None,
    )


def test_scroller_down_sends_single_scroll_op_with_wheel_steps():
    bridge = FakeBridge()
    runner = FakeRunner()
    scroller = make_scroller(bridge, wheel_steps=3, runner=runner)

    succeeded = scroller.scroll_down(FAKE_WINDOW, visible_targets=[])

    assert succeeded is True
    # V2：单次 scroll op 承载全部步数（激活只做一次，op 内部发 Page_Down×steps）。
    assert len(bridge.scroll_calls) == 1
    assert bridge.scroll_calls[0] == {
        "frame": "公众号",
        "direction": "down",
        "steps": 3,
    }
    # V10：发键前以精确 xid 激活窗口。
    assert runner.commands == [["xdotool", "windowactivate", XID]]


def test_scroller_up_maps_to_page_up_direction():
    bridge = FakeBridge()
    scroller = make_scroller(bridge)

    succeeded = scroller.scroll_up(FAKE_WINDOW, visible_targets=[])

    assert succeeded is True
    assert bridge.scroll_calls[0]["direction"] == "up"


def test_scroller_honors_call_level_wheel_steps_override():
    bridge = FakeBridge()
    scroller = make_scroller(bridge, wheel_steps=5)

    scroller.scroll(
        FAKE_WINDOW,
        visible_targets=[],
        direction="down",
        wheel_steps=7,
    )

    assert bridge.scroll_calls[0]["steps"] == 7


def test_scroller_invalid_direction_raises():
    scroller = make_scroller(FakeBridge())

    with pytest.raises(ValueError):
        scroller.scroll(FAKE_WINDOW, visible_targets=[], direction="sideways")


def test_scroller_returns_false_when_op_reports_failure():
    bridge = FakeBridge(scroll_result={"ok": False, "method": "xdotool-page-key"})
    scroller = make_scroller(bridge)

    assert scroller.scroll_down(FAKE_WINDOW, visible_targets=[]) is False


def test_scroller_wheel_steps_property_exposes_default():
    scroller = make_scroller(FakeBridge(), wheel_steps=4)

    assert scroller.wheel_steps == 4


def make_clicker(bridge: FakeBridge, *, windows=None) -> AtspiArticleClicker:
    return AtspiArticleClicker(
        bridge=bridge,
        window_lister=(lambda: list(FAKE_X11_WINDOWS)) if windows is None else windows,
    )


def test_clicker_presses_matched_card():
    bridge = FakeBridge()
    clicker = make_clicker(bridge)
    target = make_target()

    result = clicker.click(target)

    assert bridge.press_calls == [
        {
            "frame": "公众号",
            "role": "button",
            "name_contains": "深度解读：Linux 支持",
        }
    ]
    assert result.method == "atspi_press"
    assert result.target_handle == HANDLE
    assert (result.click_x, result.click_y) == (400, 240)


def test_clicker_raises_with_dump_summary_on_miss():
    bridge = FakeBridge(press_result={"pressed": False, "matched": None})
    clicker = make_clicker(bridge)

    with pytest.raises(RuntimeError) as excinfo:
        clicker.click(make_target())

    message = str(excinfo.value)
    assert "深度解读：Linux 支持" in message
    # Review Focus #5：未命中异常携带树诊断摘要，便于定位卡片消失/漂移。
    assert "button:深度解读" in message
    assert bridge.dump_calls == [{"frame": "公众号", "max_depth": 14}]


def test_clicker_raises_when_action_press_rejected():
    bridge = FakeBridge(
        press_result={"pressed": False, "matched": "深度解读：Linux 支持 阅读 188 赞 10"}
    )
    clicker = make_clicker(bridge)

    with pytest.raises(RuntimeError):
        clicker.click(make_target())


def test_clicker_rejects_empty_title_without_pressing():
    bridge = FakeBridge()
    clicker = make_clicker(bridge)

    with pytest.raises(RuntimeError):
        clicker.click(make_target(title=""))

    assert bridge.press_calls == []


def test_clicker_raises_when_home_window_gone():
    bridge = FakeBridge()
    clicker = make_clicker(bridge, windows=lambda: [])

    with pytest.raises(RuntimeError):
        clicker.click(make_target())


def test_click_point_raises_with_guidance():
    # V9：Linux 主页树无“余下 N 篇”入口，坐标点击路径无已验证实现；
    # 显式报错优于误点（more-trigger 路径在 Linux 不会触发）。
    clicker = make_clicker(FakeBridge())

    with pytest.raises(RuntimeError) as excinfo:
        clicker.click_point(HANDLE, 400, 240)

    assert "click" in str(excinfo.value).lower()