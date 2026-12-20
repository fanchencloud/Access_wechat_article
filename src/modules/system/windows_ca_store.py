r"""Windows 用户根证书库管理：mitmproxy CA 查询/安装（certutil）。

WeChatAppEx 走系统代理时按 Windows 证书库校验 TLS：CA 不在根证书库里，
MITM 握手在客户端侧直接失败，页面与捕获双双落空。安装态判定以证书内容
（DER SHA1 指纹）匹配为准，而非昵称/颁发者——.mitmproxy 重新生成后 CA
会更换，信任库里残留的旧 CA 指纹与新证书不一致即视为未安装（2026-12-20
实证：信任库指纹 EBF4…（12-18 生成）≠ 当前 CA F5F1…（12-19 生成），
两篇文章捕获零命中）。

与 LinuxCaStore 同策略：certutil 包装、runner 注入、内容判定。检测只用
certutil（部分锁定环境 PowerShell 的 Cert:\ 提供程序不可用，2026-12-20
实证 DriveNotFoundException），安装走 certutil -user -addstore Root。
"""
from __future__ import annotations

import base64
import hashlib
import re
import subprocess
from collections.abc import Callable, Sequence
from pathlib import Path

# certutil 输出中的 40 位十六进制：序列号与证书哈希都是这个形态。
_HEX40 = re.compile(r"\b[0-9a-fA-F]{40}\b")
# 序列号行同样含 40 位 hex；跳过以免把序列号误当指纹。
_SERIAL_LINE_MARKERS = ("序列号", "serialnumber", "serial number")
_PEM_BEGIN = "-----BEGIN CERTIFICATE-----"
_PEM_END = "-----END CERTIFICATE-----"

Runner = Callable[[Sequence[str]], str]

CA_INSTALL_GUIDE = "系统配置 -> 诊断工具 -> MITM 管理 -> CA证书安装"


class WindowsCaStore:
    """certutil 包装：零参可构造，runner 关键字注入（测试与装配用）。"""

    def __init__(self, runner: Runner | None = None) -> None:
        self._runner: Runner = runner if runner is not None else _subprocess_runner

    def is_installed(self, ca_cert_path: Path) -> bool:
        """当前用户根证书库中是否存在同内容证书；证书文件不可解析时 False。"""

        thumbprint = _certificate_thumbprint(ca_cert_path)
        if thumbprint is None:
            return False
        return thumbprint in self._store_thumbprints()

    def ensure_installed(self, ca_cert_path: Path) -> None:
        """未安装则安装；失败抛 RuntimeError（附手动安装指引）。

        证书文件缺失/不可解析时静默跳过：CA 缺失不构成硬失败（监听器
        启动时会自行生成），安装不了也不该阻断采集主链路之外的场景。
        """

        target = _certificate_thumbprint(ca_cert_path)
        if target is None:
            return
        if target in self._store_thumbprints():
            return
        installable = _installable_file(ca_cert_path)
        if installable is None:
            return
        try:
            self._run(["certutil", "-user", "-addstore", "Root", str(installable)])
        except Exception as exc:
            raise RuntimeError(
                "MITM CA 证书未安装到当前用户根证书库，文章捕获将无法通过 "
                f"TLS 校验：{exc}（可手动执行：{CA_INSTALL_GUIDE}）"
            ) from exc

    def _store_thumbprints(self) -> set[str]:
        listing = self._run(["certutil", "-user", "-store", "Root"])
        thumbprints: set[str] = set()
        for line in listing.splitlines():
            lowered = line.lower()
            if any(marker in lowered for marker in _SERIAL_LINE_MARKERS):
                continue
            thumbprints.update(
                token.upper() for token in _HEX40.findall(line)
            )
        return thumbprints

    def _run(self, argv: Sequence[str]) -> str:
        try:
            return self._runner(argv)
        except FileNotFoundError as exc:
            raise RuntimeError("certutil 缺失，无法检测/安装 Windows CA 证书") from exc


def _certificate_thumbprint(ca_cert_path: Path) -> str | None:
    """证书文件的 SHA1 指纹（大写 hex）；PEM armor 与 DER 二进制均可。"""

    der = _certificate_der(ca_cert_path)
    if der is None:
        return None
    return hashlib.sha1(der).hexdigest().upper()


def _certificate_der(ca_cert_path: Path) -> bytes | None:
    path = Path(ca_cert_path)
    if not path.is_file():
        return None
    try:
        raw = path.read_bytes()
    except OSError:
        return None
    if raw.lstrip()[:1] == b"-" or path.suffix.lower() == ".pem":
        try:
            text = raw.decode("utf-8", errors="replace")
        except Exception:
            return None
        start = text.find(_PEM_BEGIN)
        end = text.find(_PEM_END)
        if start < 0 or end <= start:
            return None
        body = text[start + len(_PEM_BEGIN) : end]
        try:
            return base64.b64decode(body)
        except Exception:
            return None
    return raw


def _installable_file(ca_cert_path: Path) -> Path | None:
    """优先用给定路径安装；不存在时回退同目录 .cer/.pem。"""

    path = Path(ca_cert_path)
    if path.is_file():
        return path
    for suffix in (".cer", ".pem"):
        candidate = path.with_suffix(suffix)
        if candidate.is_file():
            return candidate
    return None


def _subprocess_runner(argv: Sequence[str]) -> str:
    proc = subprocess.run(list(argv), capture_output=True, text=True, check=True)
    return proc.stdout