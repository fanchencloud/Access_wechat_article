from __future__ import annotations

import json
from pathlib import Path

from src.services.runtime.startup_self_check_service import (
    PLAYWRIGHT_INSTALLATION_MARKER,
    StartupSelfCheckService,
    _default_playwright_chromium_checker,
    _expected_browser_dir_names,
)


def _write_browsers_json(path: Path, entries: list[dict]) -> Path:
    path.write_text(json.dumps({"browsers": entries}), encoding="utf-8")
    return path


def _make_browser_dir(root: Path, name: str, *, marker: bool = True) -> None:
    directory = root / name
    directory.mkdir(parents=True, exist_ok=True)
    if marker:
        (directory / PLAYWRIGHT_INSTALLATION_MARKER).write_text("", encoding="utf-8")


def _monkeypatch_expected(monkeypatch, names: list[str] | None) -> None:
    monkeypatch.setattr(
        "src.services.runtime.startup_self_check_service._expected_browser_dir_names",
        lambda: names,
    )


def test_expected_browser_dir_names_maps_hyphenated_names(tmp_path):
    browsers_json = _write_browsers_json(
        tmp_path / "browsers.json",
        [
            {"name": "chromium", "revision": "1260"},
            {"name": "chromium-headless-shell", "revision": "1260"},
            {"name": "firefox", "revision": "1500"},
            {"name": "ffmpeg", "revision": "1013"},
        ],
    )
    assert _expected_browser_dir_names(browsers_json_path=browsers_json) == [
        "chromium-1260",
        "chromium_headless_shell-1260",
    ]


def test_expected_browser_dir_names_returns_none_for_unreadable_or_empty(tmp_path):
    assert _expected_browser_dir_names(browsers_json_path=tmp_path / "nope.json") is None
    broken = tmp_path / "broken.json"
    broken.write_text("{not json", encoding="utf-8")
    assert _expected_browser_dir_names(browsers_json_path=broken) is None
    not_object = tmp_path / "list.json"
    not_object.write_text("[]", encoding="utf-8")
    assert _expected_browser_dir_names(browsers_json_path=not_object) is None
    empty = _write_browsers_json(tmp_path / "empty.json", [])
    assert _expected_browser_dir_names(browsers_json_path=empty) is None


def test_checker_passes_when_expected_builds_fully_installed(tmp_path, monkeypatch):
    browsers_root = tmp_path / ".playwright-browsers"
    _make_browser_dir(browsers_root, "chromium-1260")
    _make_browser_dir(browsers_root, "chromium_headless_shell-1260")
    # 旧版本 playwright 遗留目录：版本匹配时应被忽略。
    _make_browser_dir(browsers_root, "chromium-1223")
    _monkeypatch_expected(monkeypatch, ["chromium-1260", "chromium_headless_shell-1260"])
    assert _default_playwright_chromium_checker(tmp_path) is True


def test_checker_fails_on_stale_build_mismatch(tmp_path, monkeypatch):
    # 回归：playwright 升级后磁盘上只有旧构建（1223），新构建（1260）缺失。
    # 旧实现"任意 chromium* 目录存在即通过"会放行，直到子进程 launch 才报错。
    browsers_root = tmp_path / ".playwright-browsers"
    _make_browser_dir(browsers_root, "chromium-1223")
    _make_browser_dir(browsers_root, "chromium_headless_shell-1223")
    _monkeypatch_expected(monkeypatch, ["chromium-1260", "chromium_headless_shell-1260"])
    assert _default_playwright_chromium_checker(tmp_path) is False


def test_checker_fails_when_installation_marker_missing(tmp_path, monkeypatch):
    browsers_root = tmp_path / ".playwright-browsers"
    _make_browser_dir(browsers_root, "chromium-1260", marker=False)
    _make_browser_dir(browsers_root, "chromium_headless_shell-1260")
    _monkeypatch_expected(monkeypatch, ["chromium-1260", "chromium_headless_shell-1260"])
    assert _default_playwright_chromium_checker(tmp_path) is False


def test_checker_falls_back_to_any_chromium_dir_when_expectations_unknown(tmp_path, monkeypatch):
    browsers_root = tmp_path / ".playwright-browsers"
    _make_browser_dir(browsers_root, "chromium-1223")
    _monkeypatch_expected(monkeypatch, None)
    assert _default_playwright_chromium_checker(tmp_path) is True


def test_checker_fails_without_browser_root(tmp_path, monkeypatch):
    _monkeypatch_expected(monkeypatch, ["chromium-1260", "chromium_headless_shell-1260"])
    assert _default_playwright_chromium_checker(tmp_path) is False


def test_check_item_reports_warning_with_install_command(tmp_path):
    service = StartupSelfCheckService(
        project_root=tmp_path,
        playwright_chromium_checker=lambda root: False,
    )
    item = service._check_playwright_chromium()
    assert item["key"] == "playwright_chromium"
    assert item["status"] == "warning"
    assert "匹配" in item["message"]
    assert "playwright install" in item["action"]