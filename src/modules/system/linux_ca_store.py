"""Linux NSS 证书库管理：mitmproxy CA 装入/查询/移除（certutil）。

WeChatAppEx 用 NSS 校验 TLS（spec C6）：CA 装入 ~/.pki/nssdb 后零 TLS 错误。
CA 常驻不卸载（计划 Global Constraint）。
"""
from __future__ import annotations

import subprocess
from collections.abc import Callable, Sequence
from pathlib import Path

from src.modules.system.linux_system_proxy import CommandRunner

CA_NICKNAME = "awa-mitmproxy-ca"


class LinuxCaStore:
    """certutil 包装：零参可构造，runner/nss_dir 关键字注入（测试与装配用）。"""

    def __init__(
        self,
        runner: CommandRunner | None = None,
        nss_dir: Path | None = None,
    ) -> None:
        self._runner: CommandRunner = runner if runner is not None else _subprocess_runner
        self._nss_dir: Path = nss_dir if nss_dir is not None else Path.home() / ".pki" / "nssdb"

    def is_installed(self) -> bool:
        listing = self._run(["certutil", "-d", self._db_uri(), "-L"])
        return CA_NICKNAME in listing

    def install(self, ca_cert_path: Path) -> None:
        if not (self._nss_dir / "cert9.db").exists():
            self._run(["certutil", "-d", self._db_uri(), "-N", "--empty"])
        self._run(
            [
                "certutil",
                "-d",
                self._db_uri(),
                "-A",
                "-t",
                "C,,",
                "-n",
                CA_NICKNAME,
                "-i",
                str(ca_cert_path),
            ]
        )

    def uninstall(self) -> None:
        self._run(["certutil", "-d", self._db_uri(), "-D", "-n", CA_NICKNAME])

    def _db_uri(self) -> str:
        return f"sql:{self._nss_dir}"

    def _run(self, argv: Sequence[str]) -> str:
        try:
            return self._runner(argv)
        except FileNotFoundError as exc:
            raise RuntimeError(
                "certutil 缺失，请先安装 libnss3-tools：sudo apt install libnss3-tools"
            ) from exc


def _subprocess_runner(argv: Sequence[str]) -> str:
    proc = subprocess.run(list(argv), capture_output=True, text=True, check=True)
    return proc.stdout