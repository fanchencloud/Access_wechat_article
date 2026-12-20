"""linux_atspi_bridge：命令组装、stdout JSON 解析、错误路径、system python 回退。"""
from __future__ import annotations

import json
import sys

import pytest

from src.modules.window import linux_atspi_bridge as bridge


class FakeProc:
    def __init__(self, returncode: int = 0, stdout: str = "{}", stderr: str = "") -> None:
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


class FakeSubprocess:
    TimeoutExpired = bridge.subprocess.TimeoutExpired

    def __init__(self, proc: FakeProc) -> None:
        self.proc = proc
        self.argvs: list[list[str]] = []

    def run(self, argv, **kwargs):
        self.argvs.append(list(argv))
        return self.proc


def test_atspi_call_builds_command_and_parses(monkeypatch: pytest.MonkeyPatch) -> None:
    stub = FakeSubprocess(
        FakeProc(stdout='{"pressed": true, "matched": "重新加载"}')
    )
    monkeypatch.setattr(bridge, "subprocess", stub)
    monkeypatch.setattr(bridge, "resolve_system_python", lambda: "/fake/python3")
    out = bridge.atspi_call(
        "press", {"frame": "公众号", "role": "button", "name_contains": "重新加载"}
    )
    assert out == {"pressed": True, "matched": "重新加载"}
    argv = stub.argvs[0]
    assert argv[0] == "/fake/python3"
    assert argv[1] == str(bridge.ATSPI_OPS_PATH)
    assert argv[2] == "press"
    assert json.loads(argv[3]) == {
        "frame": "公众号",
        "role": "button",
        "name_contains": "重新加载",
    }


def test_atspi_call_nonzero_exit_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    stub = FakeSubprocess(FakeProc(returncode=1, stderr="boom"))
    monkeypatch.setattr(bridge, "subprocess", stub)
    monkeypatch.setattr(bridge, "resolve_system_python", lambda: "/fake/python3")
    with pytest.raises(bridge.AtspiBridgeError, match="boom"):
        bridge.atspi_call("app-list")


def test_resolve_system_python_fallback_and_raise() -> None:
    assert bridge.resolve_system_python(probe=lambda exe: exe == sys.executable) == sys.executable
    with pytest.raises(bridge.AtspiBridgeError, match="python3-gi"):
        bridge.resolve_system_python(probe=lambda exe: False)