"""Task 17：自检/诊断 Linux 最小适配集测试（spec §5.5/§5.6/§5.7）。

覆盖：
- CapturePreflightService：Linux CA 走 .pem + NSS 库检查/自动安装；依赖不含 uiautomation；Windows 现状保持。
- StartupSelfCheckService：Linux 依赖项（gi/Atspi、certutil、xdotool、xwininfo、gsettings + apt 指引）、
  a11y 开关代置位告知（V4 Orca 文案）、CA .pem 化与 Linux 指引、Playwright 命令平台化。
- dev_server：代理快照消息识别 Linux 编码；CA 端点（install/delete/status）Linux 分支。
"""

from __future__ import annotations

import sqlite3
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

import src.services.runtime.preflight_service as preflight_mod
import src.services.runtime.startup_self_check_service as self_check_mod
from src.domain.enums import TaskStatus
from src.domain.models import TaskContext
from src.modules.proxy.proxy_state import ProxySnapshot
from src.services.runtime.preflight_service import CapturePreflightService
from src.services.runtime.startup_self_check_service import StartupSelfCheckService
from src.storage.sqlite.database_initializer import REQUIRED_TABLES


def make_database(path) -> Path:
    """创建带 v2.1 必要表的空数据库（validate_database 只查完整性与表存在）。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(target)
    try:
        for table in REQUIRED_TABLES:
            connection.execute(f"CREATE TABLE {table} (id INTEGER PRIMARY KEY)")
        connection.commit()
    finally:
        connection.close()
    return target


class FakeCaStore:
    def __init__(self, *, installed: bool = False) -> None:
        self._installed = installed
        self.installed: list = []
        self.uninstalled = 0

    def is_installed(self, ca_cert_path) -> bool:
        return self._installed

    def is_nickname_installed(self) -> bool:
        return self._installed

    def install(self, ca_cert_path) -> None:
        self.installed.append(ca_cert_path)
        self._installed = True

    def uninstall(self) -> None:
        self.uninstalled += 1
        self._installed = False


class FakeA11ySwitch:
    def __init__(self, *, changed: bool) -> None:
        self._changed = changed
        self.calls = 0

    def ensure_enabled(self) -> bool:
        self.calls += 1
        return self._changed


def make_preflight_context(tmp_path) -> TaskContext:
    return TaskContext(
        task_id="task-linux-1",
        proxy_lease_id="lease-1",
        db_path=make_database(tmp_path / "data" / "db" / "test.db"),
        storage_root=tmp_path / "data" / "articles",
        temp_dir=tmp_path / "data" / "temp",
        started_at=datetime.now(),
    )


# ---------------------------------------------------------------------------
# CapturePreflightService（spec §5.7 第 1 条）
# ---------------------------------------------------------------------------


def test_preflight_linux_checks_pem_and_nss_not_cer(tmp_path, monkeypatch):
    """Linux：CA 检查走 .pem + NSS 库；NSS 缺失自动安装；不误报 .cer 缺失。"""
    monkeypatch.setattr(preflight_mod, "is_linux", lambda: True)
    cer_path = tmp_path / ".mitmproxy" / "mitmproxy-ca-cert.cer"
    pem_path = tmp_path / ".mitmproxy" / "mitmproxy-ca-cert.pem"
    pem_path.parent.mkdir(parents=True)
    pem_path.write_text("pem-content", encoding="utf-8")

    store = FakeCaStore(installed=False)
    service = CapturePreflightService(
        proxy_host="127.0.0.1",
        proxy_port=18000,
        ca_cert_path=cer_path,
        port_in_use=lambda host, port: False,
        dependency_checker=lambda names: (),
        ca_store_factory=lambda: store,
    )

    result = service.run(make_preflight_context(tmp_path))

    assert result.status == TaskStatus.SUCCESS
    assert store.installed == [pem_path]


def test_preflight_windows_unchanged(tmp_path, monkeypatch):
    """is_linux False：CA .cer 检查与依赖清单保持现状。"""
    monkeypatch.setattr(preflight_mod, "is_linux", lambda: False)
    cer_path = tmp_path / ".mitmproxy" / "mitmproxy-ca-cert.cer"

    recorded: list[tuple[str, ...]] = []

    def checker(names):
        recorded.append(tuple(names))
        return ()

    service = CapturePreflightService(
        proxy_host="127.0.0.1",
        proxy_port=18000,
        ca_cert_path=cer_path,
        port_in_use=lambda host, port: False,
        dependency_checker=checker,
    )
    context = make_preflight_context(tmp_path)

    missing_result = service.run(context)
    assert missing_result.status == TaskStatus.FAILED
    assert "MITM CA 证书不存在" in missing_result.message

    cer_path.parent.mkdir(parents=True)
    cer_path.write_text("cer-content", encoding="utf-8")
    ok_result = service.run(context)
    assert ok_result.status == TaskStatus.SUCCESS
    assert recorded == [("mitmproxy", "uiautomation")]


# ---------------------------------------------------------------------------
# StartupSelfCheckService（spec §5.5/§5.7）
# ---------------------------------------------------------------------------


def make_self_check_config(tmp_path):
    """构造自检所需的最小 config；目录/数据库/配置文件齐全避免无关 fatal。"""
    database_path = make_database(tmp_path / "data" / "db" / "test.db")
    (tmp_path / "src" / "config").mkdir(parents=True, exist_ok=True)
    (tmp_path / "src" / "config" / "system.yaml").write_text("", encoding="utf-8")
    (tmp_path / "data").mkdir(parents=True, exist_ok=True)
    (tmp_path / "data" / "custom.yaml").write_text("", encoding="utf-8")
    return SimpleNamespace(
        software=SimpleNamespace(version="1.0.0-test", data_schema_version="2026.1"),
        storage=SimpleNamespace(
            article_storage_root=tmp_path / "data" / "articles",
            db_dir=tmp_path / "data" / "db",
            temp_dir=tmp_path / "data" / "temp",
            log_dir=tmp_path / "data" / "logs",
            database_path=database_path,
        ),
        proxy=SimpleNamespace(
            confdir=tmp_path / ".mitmproxy",
            ca_cert_path=str(tmp_path / ".mitmproxy" / "mitmproxy-ca-cert.cer"),
        ),
    )


def items_by_key(result) -> dict:
    return {str(item["key"]): item for item in result["items"]}


def test_a11y_switch_ensured_at_startup_with_notice(tmp_path, monkeypatch):
    """Linux 启动自检：ensure_enabled 代置位成功 → 输出含 V4 Orca 告知。"""
    monkeypatch.setattr(self_check_mod, "is_linux", lambda: True)
    switch = FakeA11ySwitch(changed=True)
    service = StartupSelfCheckService(
        project_root=tmp_path,
        a11y_switch_factory=lambda: switch,
        linux_dependency_checker=lambda name: True,
    )

    result = service.run(make_self_check_config(tmp_path))

    a11y_item = items_by_key(result)["a11y_switch"]
    assert switch.calls == 1
    assert a11y_item["ok"] is True
    assert "无障碍" in a11y_item["message"]
    assert "Orca" in a11y_item["message"]
    assert "mask" in a11y_item["message"]


def test_self_check_linux_dependency_items_missing(tmp_path, monkeypatch):
    """Linux 依赖项：缺失时输出 apt 指引；Windows 依赖清单不受影响。"""
    monkeypatch.setattr(self_check_mod, "is_linux", lambda: True)
    service = StartupSelfCheckService(
        project_root=tmp_path,
        a11y_switch_factory=lambda: FakeA11ySwitch(changed=False),
        linux_dependency_checker=lambda name: name != "certutil",
    )

    result = service.run(make_self_check_config(tmp_path))

    items = items_by_key(result)
    missing_item = items["dependency_linux_certutil"]
    assert missing_item["ok"] is False
    assert "apt install" in missing_item["action"]
    assert "python3-gi" in missing_item["action"]
    assert items["dependency_linux_gi_atspi"]["ok"] is True
    assert items["dependency_linux_gsettings"]["ok"] is True
    assert "dependency_uiautomation" not in items


def test_self_check_playwright_action_platform_conditional(tmp_path, monkeypatch):
    """Playwright 安装指引：Linux 用 shell 语法，Windows 保持 PowerShell 现状。"""
    config = make_self_check_config(tmp_path)

    monkeypatch.setattr(self_check_mod, "is_linux", lambda: True)
    linux_service = StartupSelfCheckService(
        project_root=tmp_path,
        a11y_switch_factory=lambda: FakeA11ySwitch(changed=False),
        linux_dependency_checker=lambda name: True,
    )
    linux_item = items_by_key(linux_service.run(config))["playwright_chromium"]
    assert "$env:" not in linux_item["action"]
    assert "PLAYWRIGHT_BROWSERS_PATH=" in linux_item["action"]

    monkeypatch.setattr(self_check_mod, "is_linux", lambda: False)
    windows_service = StartupSelfCheckService(project_root=tmp_path)
    windows_item = items_by_key(windows_service.run(config))["playwright_chromium"]
    assert "$env:" in windows_item["action"]


def test_self_check_linux_ca_uses_pem_and_guide(tmp_path, monkeypatch):
    """Linux 自检 CA 项：.cer 配置解析为 .pem 展示，指引换 Linux 文案。"""
    monkeypatch.setattr(self_check_mod, "is_linux", lambda: True)
    service = StartupSelfCheckService(
        project_root=tmp_path,
        ca_status_checker=lambda _config: {
            "caFileExists": True,
            "projectCertificateInstalled": False,
        },
        a11y_switch_factory=lambda: FakeA11ySwitch(changed=False),
        linux_dependency_checker=lambda name: True,
    )

    result = service.run(make_self_check_config(tmp_path))

    items = items_by_key(result)
    assert "mitmproxy-ca-cert.pem" in items["mitm_ca_file"]["message"]
    assert "certutil" in items["mitm_ca_installed"]["action"]
    assert "NSS" in items["mitm_ca_installed"]["action"]


# ---------------------------------------------------------------------------
# dev_server：代理消息与 CA 端点（spec §5.6/§5.7）
# ---------------------------------------------------------------------------


def test_format_proxy_snapshot_message_linux_encoding():
    """Linux 快照 server 编码（http=…;https=…）输出人类可读串；Windows 原样保持。"""
    import dev_server

    linux_snapshot = ProxySnapshot(
        enabled=True,
        server="http=127.0.0.1:18000;https=127.0.0.1:18000",
    )
    message = dev_server._format_system_proxy_snapshot_for_message(linux_snapshot)
    assert "127.0.0.1:18000" in message
    assert "http=" not in message

    windows_snapshot = ProxySnapshot(enabled=True, server="10.0.0.1:8080")
    assert (
        dev_server._format_system_proxy_snapshot_for_message(windows_snapshot)
        == "10.0.0.1:8080"
    )


def make_fake_backend(tmp_path, ca_cert_path):
    return SimpleNamespace(
        project_root=tmp_path,
        runtime=SimpleNamespace(
            config=SimpleNamespace(
                proxy=SimpleNamespace(ca_cert_path=ca_cert_path),
            )
        ),
        command_runner=None,
        append_log=None,
    )


def test_install_ca_certificate_linux_branch(tmp_path, monkeypatch):
    """Linux CA 安装端点：经 NSS store 安装 .pem（certutil 序列封装在 LinuxCaStore）。"""
    import dev_server

    monkeypatch.setattr(dev_server, "is_linux", lambda: True)
    store = FakeCaStore(installed=False)
    monkeypatch.setattr(dev_server, "_linux_ca_store", lambda: store)
    pem_path = tmp_path / ".mitmproxy" / "mitmproxy-ca-cert.pem"
    pem_path.parent.mkdir(parents=True)
    pem_path.write_text("pem-content", encoding="utf-8")
    backend = make_fake_backend(
        tmp_path, str(tmp_path / ".mitmproxy" / "mitmproxy-ca-cert.cer")
    )

    payload = dev_server._install_ca_certificate_payload(backend)

    assert payload["ok"] is True
    assert payload["status"] == "installed"
    assert store.installed == [tmp_path / ".mitmproxy" / "mitmproxy-ca-cert.pem"]


def test_ca_endpoints_linux_delete_and_status(tmp_path, monkeypatch):
    """Linux CA 删除/状态端点：删除走 NSS uninstall；状态报 .pem 与 NSS 安装态。"""
    import dev_server

    monkeypatch.setattr(dev_server, "is_linux", lambda: True)
    store = FakeCaStore(installed=True)
    monkeypatch.setattr(dev_server, "_linux_ca_store", lambda: store)
    backend = make_fake_backend(
        tmp_path, str(tmp_path / ".mitmproxy" / "mitmproxy-ca-cert.cer")
    )

    delete_payload = dev_server._delete_mitm_ca_certificates_payload(
        backend, {"thumbprints": ["ABC123"]}
    )
    assert delete_payload["ok"] is True
    assert store.uninstalled == 1

    status_payload = dev_server._ca_certificate_status_payload(backend)
    assert status_payload["projectCertificateInstalled"] is False
    assert ".pem" in status_payload["currentCaPath"]
    assert status_payload["storePath"] != "Cert:\\CurrentUser\\Root"