"""LinuxCaStore：按证书内容判定安装态（昵称无关）、certutil 参数形状与缺工具指引。

E2E 实证（2026-12-20）：历史环境可能以其它昵称装入同一 CA（spike 残留
awa-linux-spike-mitmproxy 与项目 CA 同指纹）；昵称判定会漏报，且
certutil -A 对已存在内容静默去重（exit 0 但不新增条目）。故判定以
DER sha256 内容匹配为准。
"""
from __future__ import annotations

import base64
from pathlib import Path

import pytest

from src.modules.system.linux_ca_store import CA_NICKNAME, LinuxCaStore


def make_pem(seed: int) -> str:
    """构造可 base64 解码的伪 PEM（内容判定只做 base64+sha256，不解析 X.509）。"""

    body = base64.b64encode(bytes([seed]) * 64).decode()
    lines = [body[i : i + 64] for i in range(0, len(body), 64)]
    return (
        "-----BEGIN CERTIFICATE-----\n"
        + "\n".join(lines)
        + "\n-----END CERTIFICATE-----\n"
    )


TABLE_HEADER = (
    "Certificate Nickname                                         Trust Attributes\n"
    "                                                             SSL,S/MIME,JAR/XPI\n"
    "\n"
)


class CertutilRunner:
    """假 certutil：-L 返回真实表格清单；-L -n <nick> -a 返回预置 PEM；记录调用。"""

    def __init__(
        self, certs: dict[str, str] | None = None, missing: bool = False
    ) -> None:
        self.certs: dict[str, str] = certs or {}
        self.missing = missing
        self.calls: list[list[str]] = []

    def __call__(self, argv) -> str:
        self.calls.append(list(argv))
        if self.missing:
            raise FileNotFoundError(2, "No such file or directory: 'certutil'")
        if "-L" in argv:
            if "-a" in argv:
                return self.certs.get(argv[argv.index("-n") + 1], "")
            return TABLE_HEADER + "".join(f"{nick}\n" for nick in self.certs)
        return ""

    def find(self, flag: str) -> list[list[str]]:
        return [c for c in self.calls if flag in c]


def test_is_installed_matches_content_under_foreign_nickname(tmp_path: Path) -> None:
    pem = tmp_path / "ca.pem"
    pem.write_text(make_pem(7))
    runner = CertutilRunner(certs={"awa-linux-spike-mitmproxy": make_pem(7)})
    store = LinuxCaStore(runner=runner, nss_dir=tmp_path / "nssdb")
    assert store.is_installed(pem) is True


def test_is_installed_false_when_content_absent(tmp_path: Path) -> None:
    pem = tmp_path / "ca.pem"
    pem.write_text(make_pem(7))
    runner = CertutilRunner(certs={"other-ca": make_pem(1)})
    store = LinuxCaStore(runner=runner, nss_dir=tmp_path / "nssdb")
    assert store.is_installed(pem) is False


def test_is_installed_matches_production_nickname_too(tmp_path: Path) -> None:
    pem = tmp_path / "ca.pem"
    pem.write_text(make_pem(3))
    runner = CertutilRunner(certs={CA_NICKNAME: make_pem(3)})
    store = LinuxCaStore(runner=runner, nss_dir=tmp_path / "nssdb")
    assert store.is_installed(pem) is True


def test_install_skips_when_content_already_present(tmp_path: Path) -> None:
    """内容已受信（任意昵称）时 install 为 no-op：避免 certutil -A 静默去重困惑。"""

    pem = tmp_path / "ca.pem"
    pem.write_text(make_pem(7))
    (tmp_path / "nssdb").mkdir()
    (tmp_path / "nssdb" / "cert9.db").write_text("")
    runner = CertutilRunner(certs={"awa-linux-spike-mitmproxy": make_pem(7)})
    store = LinuxCaStore(runner=runner, nss_dir=tmp_path / "nssdb")
    store.install(pem)
    assert runner.find("-A") == []
    assert runner.find("-N") == []


def test_install_creates_db_when_missing(tmp_path: Path) -> None:
    runner = CertutilRunner(certs={"other": make_pem(1)})
    store = LinuxCaStore(runner=runner, nss_dir=tmp_path / "nssdb")
    pem = tmp_path / "ca.pem"
    pem.write_text(make_pem(7))
    store.install(pem)
    assert runner.find("-N") == [
        ["certutil", "-d", f"sql:{tmp_path / 'nssdb'}", "-N", "--empty"]
    ]
    assert runner.find("-A") == [
        [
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
    ]


def test_install_skips_db_create_when_present(tmp_path: Path) -> None:
    (tmp_path / "nssdb").mkdir()
    (tmp_path / "nssdb" / "cert9.db").write_text("")
    runner = CertutilRunner(certs={"other": make_pem(1)})
    store = LinuxCaStore(runner=runner, nss_dir=tmp_path / "nssdb")
    store.install(tmp_path / "ca.pem")
    assert runner.find("-N") == []
    assert len(runner.find("-A")) == 1


def test_missing_certutil_raises_with_install_hint(tmp_path: Path) -> None:
    pem = tmp_path / "ca.pem"
    pem.write_text(make_pem(7))
    runner = CertutilRunner(missing=True)
    store = LinuxCaStore(runner=runner, nss_dir=tmp_path / "nssdb")
    with pytest.raises(RuntimeError, match="libnss3-tools"):
        store.is_installed(pem)


def test_is_nickname_installed_tracks_production_nickname(tmp_path: Path) -> None:
    runner = CertutilRunner(certs={CA_NICKNAME: make_pem(7), "other": make_pem(1)})
    store = LinuxCaStore(runner=runner, nss_dir=tmp_path / "nssdb")
    assert store.is_nickname_installed() is True
    runner2 = CertutilRunner(certs={"awa-linux-spike-mitmproxy": make_pem(7)})
    assert (
        LinuxCaStore(runner=runner2, nss_dir=tmp_path / "nssdb").is_nickname_installed()
        is False
    )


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