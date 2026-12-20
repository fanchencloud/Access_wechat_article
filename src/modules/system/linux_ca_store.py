"""Linux NSS 证书库管理：mitmproxy CA 装入/查询/移除（certutil）。

WeChatAppEx 用 NSS 校验 TLS（spec C6）：CA 装入 ~/.pki/nssdb 后零 TLS 错误。
CA 常驻不卸载（计划 Global Constraint）。

安装态判定以证书内容（PEM base64 → DER sha256）匹配为准，而非昵称：
历史环境可能以其它昵称装入同一 CA（E2E 实证：spike 残留昵称与项目 CA
同指纹同序列号）；昵称判定会漏报，且 certutil -A 对库中已存在的内容
静默去重（exit 0 但不新增条目），造成"install 成功却查不到"的困惑。
内容判定纯标准库实现（base64 + hashlib），不依赖 openssl。
"""
from __future__ import annotations

import base64
import hashlib
import subprocess
from collections.abc import Callable, Sequence
from pathlib import Path

from src.modules.system.linux_system_proxy import CommandRunner

CA_NICKNAME = "awa-mitmproxy-ca"

_PEM_BEGIN = "-----BEGIN CERTIFICATE-----"
_PEM_END = "-----END CERTIFICATE-----"

# certutil -L 表格头两行（昵称列/信任列说明），解析昵称清单时跳过。
_TABLE_HEADER_MARKERS = ("Trust Attributes", "SSL,S/MIME")


class LinuxCaStore:
    """certutil 包装：零参可构造，runner/nss_dir 关键字注入（测试与装配用）。"""

    def __init__(
        self,
        runner: CommandRunner | None = None,
        nss_dir: Path | None = None,
    ) -> None:
        self._runner: CommandRunner = runner if runner is not None else _subprocess_runner
        self._nss_dir: Path = nss_dir if nss_dir is not None else Path.home() / ".pki" / "nssdb"

    def is_installed(self, ca_cert_path: Path) -> bool:
        """库中是否存在同内容证书（任意昵称）。ca 文件缺失/不可解析时 False。"""

        target = _pem_digest(ca_cert_path)
        if target is None:
            return False
        for nickname in self._list_nicknames():
            listing = self._run(
                ["certutil", "-d", self._db_uri(), "-L", "-n", nickname, "-a"]
            )
            if _pem_block_digest(listing) == target:
                return True
        return False

    def install(self, ca_cert_path: Path) -> None:
        if self.is_installed(ca_cert_path):
            # 内容已受信（任意昵称）：no-op。再 -A 同内容会被 NSS 静默去重。
            return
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

    def is_nickname_installed(self) -> bool:
        """项目昵称是否在库中（与 uninstall 按昵称删除的语义配对）。"""

        return CA_NICKNAME in self._list_nicknames()

    def uninstall(self) -> None:
        self._run(["certutil", "-d", self._db_uri(), "-D", "-n", CA_NICKNAME])

    def _list_nicknames(self) -> list[str]:
        listing = self._run(["certutil", "-d", self._db_uri(), "-L"])
        nicknames: list[str] = []
        for line in listing.splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            if any(marker in line for marker in _TABLE_HEADER_MARKERS):
                continue
            token = stripped.split()[0]
            if token and token != "Certificate":
                nicknames.append(token)
        return nicknames

    def _db_uri(self) -> str:
        return f"sql:{self._nss_dir}"

    def _run(self, argv: Sequence[str]) -> str:
        try:
            return self._runner(argv)
        except FileNotFoundError as exc:
            raise RuntimeError(
                "certutil 缺失，请先安装 libnss3-tools：sudo apt install libnss3-tools"
            ) from exc


def _pem_digest(ca_cert_path: Path) -> bytes | None:
    try:
        text = ca_cert_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    return _pem_block_digest(text)


def _pem_block_digest(text: str) -> bytes | None:
    start = text.find(_PEM_BEGIN)
    end = text.find(_PEM_END)
    if start < 0 or end <= start:
        return None
    body = text[start + len(_PEM_BEGIN) : end]
    try:
        return hashlib.sha256(base64.b64decode(body)).digest()
    except Exception:
        return None


def _subprocess_runner(argv: Sequence[str]) -> str:
    proc = subprocess.run(list(argv), capture_output=True, text=True, check=True)
    return proc.stdout