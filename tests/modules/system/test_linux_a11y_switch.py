"""LinuxA11ySwitch：ensure_enabled 翻转语义。"""
from __future__ import annotations

from src.modules.system.linux_a11y_switch import LinuxA11ySwitch


class FakeRunner:
    def __init__(self, current: str) -> None:
        self.current = current
        self.last_set: tuple[str, str, str] | None = None

    def __call__(self, argv) -> str:
        if argv[1] == "get":
            return self.current
        self.last_set = (argv[2], argv[3], argv[4])
        self.current = argv[4]
        return ""


def test_ensure_enabled_flips_and_reports() -> None:
    runner = FakeRunner(current="false")
    switch = LinuxA11ySwitch(runner=runner)
    assert switch.ensure_enabled() is True
    assert runner.last_set == (
        "org.gnome.desktop.a11y.applications",
        "screen-reader-enabled",
        "true",
    )


def test_ensure_enabled_noop_when_already_on() -> None:
    assert LinuxA11ySwitch(runner=FakeRunner(current="true")).ensure_enabled() is False