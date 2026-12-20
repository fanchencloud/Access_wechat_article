"""LinuxCaStore：certutil 参数形状与缺工具指引。"""
from __future__ import annotations

from pathlib import Path

import pytest

from src.modules.system.linux_ca_store import CA_NICKNAME, LinuxCaStore


class CertutilRunner:
    """假 certutil：记录全部调用；-L 返回预置清单；可模拟工具缺失。"""

    def __init__(self, listing: str = "", missing: bool = False) -> None:
        self.listing = listing
        self.missing = missing
        self.calls: list[list[str]] = []

    def __call__(self, argv) -> str:
        self.calls.append(list(argv))
        if self.missing:
            raise FileNotFoundError(2, "No such file or directory: 'certutil'")
        if "-L" in argv:
            return self.listing
        return ""

    def find(self, flag: str) -> list[list[str]]:
        return [c for c in self.calls if flag in c]


def test_install_creates_db_when_missing(tmp_path: Path) -> None:
    runner = CertutilRunner()
    store = LinuxCaStore(runner=runner, nss_dir=tmp_path / "nssdb")
    pem = tmp_path / "ca.pem"
    pem.write_text("pem")
    store.install(pem)
    assert runner.calls[0] == ["certutil", "-d", f"sql:{tmp_path / 'nssdb'}", "-N", "--empty"]
    assert runner.calls[1] == [
        "certutil",
        "-d",
        f"sql:{tmp_path / 'nssdb'}",
        "-A",
        "-t",
        "C,,",
        "-n",
        CA_NICKNAME,
        "-i",
        str(pem),
    ]


def test_install_skips_db_create_when_present(tmp_path: Path) -> None:
    (tmp_path / "nssdb").mkdir()
    (tmp_path / "nssdb" / "cert9.db").write_text("")
    runner = CertutilRunner()
    store = LinuxCaStore(runner=runner, nss_dir=tmp_path / "nssdb")
    store.install(tmp_path / "ca.pem")
    assert runner.find("-N") == []
    assert len(runner.find("-A")) == 1


def test_is_installed_reads_nickname(tmp_path: Path) -> None:
    runner = CertutilRunner(listing=f"Nickname: {CA_NICKNAME}\nTrust: C,,\n")
    store = LinuxCaStore(runner=runner, nss_dir=tmp_path / "nssdb")
    assert store.is_installed() is True
    runner2 = CertutilRunner(listing="Nickname: other-ca\n")
    assert LinuxCaStore(runner=runner2, nss_dir=tmp_path / "nssdb").is_installed() is False


def test_missing_certutil_raises_with_install_hint(tmp_path: Path) -> None:
    runner = CertutilRunner(missing=True)
    store = LinuxCaStore(runner=runner, nss_dir=tmp_path / "nssdb")
    with pytest.raises(RuntimeError, match="libnss3-tools"):
        store.is_installed()


def test_uninstall_deletes_nickname(tmp_path: Path) -> None:
    runner = CertutilRunner()
    store = LinuxCaStore(runner=runner, nss_dir=tmp_path / "nssdb")
    store.uninstall()
    assert runner.calls[0] == [
        "certutil",
        "-d",
        f"sql:{tmp_path / 'nssdb'}",
        "-D",
        "-n",
        CA_NICKNAME,
    ]