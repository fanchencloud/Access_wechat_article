r"""WindowsCaStore：certutil 包装的 CA 安装态判定与安装。

判定以证书内容（DER SHA1 指纹）为准，序列号行的 40 位 hex 不参与
匹配（certutil 输出里序列号与证书哈希同形态）。检测/安装都走 certutil：
部分锁定环境 PowerShell 的 Cert:\ 提供程序不可用（2026-12-20 实证）。
"""
from __future__ import annotations

import base64
import hashlib
import subprocess
from pathlib import Path

import pytest

from src.modules.system.windows_ca_store import WindowsCaStore


def _pem_file(tmp_path, der: bytes = b"fake-der-content") -> Path:
    path = tmp_path / "mitmproxy-ca-cert.pem"
    body = base64.b64encode(der).decode("ascii")
    wrapped = "\n".join(body[i : i + 64] for i in range(0, len(body), 64))
    path.write_text(
        f"-----BEGIN CERTIFICATE-----\n{wrapped}\n-----END CERTIFICATE-----\n",
        encoding="ascii",
    )
    return path


def _thumbprint(der: bytes = b"fake-der-content") -> str:
    return hashlib.sha1(der).hexdigest().upper()


class _FakeRunner:
    """certutil 替身：-store 返回可更新清单，-addstore 把指纹装入清单。"""

    def __init__(self, *, listing_lines=None, addstore_error=None):
        self.calls: list[list[str]] = []
        self._lines = list(listing_lines or [])
        self._addstore_error = addstore_error

    def __call__(self, argv):
        self.calls.append(list(argv))
        if "-store" in argv:
            return "\n".join(self._lines)
        if "-addstore" in argv:
            if self._addstore_error is not None:
                raise self._addstore_error
            # 从安装的文件反推指纹加入清单（测试 CA 内容固定）。
            self._lines.append(f"证书哈希(sha1): {_thumbprint()}")
            return "CertUtil: -addstore 命令成功完成。"
        return ""


def test_is_installed_matches_sha1_thumbprint_from_certutil_listing(tmp_path):
    pem = _pem_file(tmp_path)
    runner = _FakeRunner(
        listing_lines=[
            "================ 证书 0 ================",
            "序列号: " + "a" * 40,
            f"证书哈希(sha1): {_thumbprint().lower()}",
        ]
    )
    store = WindowsCaStore(runner=runner)

    assert store.is_installed(pem) is True
    assert runner.calls == [["certutil", "-user", "-store", "Root"]]


def test_is_installed_ignores_serial_number_hex(tmp_path):
    # 序列号与指纹同为 40 位 hex：序列号相同但指纹不同不得误判已安装。
    same_as_serial = _thumbprint()
    pem = _pem_file(tmp_path, der=b"other-content")
    runner = _FakeRunner(
        listing_lines=[
            "================ 证书 0 ================",
            "序列号: " + same_as_serial,
            "证书哈希(sha1): " + "b" * 40,
        ]
    )
    store = WindowsCaStore(runner=runner)

    assert store.is_installed(pem) is False


def test_is_installed_false_when_cert_file_missing(tmp_path):
    store = WindowsCaStore(runner=_FakeRunner())
    assert store.is_installed(tmp_path / "missing.pem") is False


def test_ensure_installed_adds_certificate_when_absent(tmp_path):
    pem = _pem_file(tmp_path)
    runner = _FakeRunner(listing_lines=["证书哈希(sha1): " + "c" * 40])
    store = WindowsCaStore(runner=runner)

    store.ensure_installed(pem)

    addstore_calls = [call for call in runner.calls if "-addstore" in call]
    assert addstore_calls == [["certutil", "-user", "-addstore", "Root", str(pem)]]


def test_ensure_installed_noop_when_already_installed(tmp_path):
    pem = _pem_file(tmp_path)
    runner = _FakeRunner(listing_lines=[f"证书哈希(sha1): {_thumbprint()}"])
    store = WindowsCaStore(runner=runner)

    store.ensure_installed(pem)

    assert all("-addstore" not in call for call in runner.calls)


def test_ensure_installed_raises_with_guidance_on_addstore_failure(tmp_path):
    pem = _pem_file(tmp_path)
    runner = _FakeRunner(
        addstore_error=subprocess.CalledProcessError(1, "certutil", stderr="拒绝访问")
    )
    store = WindowsCaStore(runner=runner)

    with pytest.raises(RuntimeError) as excinfo:
        store.ensure_installed(pem)

    assert "CA证书安装" in str(excinfo.value)


def test_ensure_installed_reads_der_cer_file(tmp_path):
    der = b"raw-der-bytes"
    cer = tmp_path / "mitmproxy-ca-cert.cer"
    cer.write_bytes(der)
    runner = _FakeRunner(
        listing_lines=["证书哈希(sha1): " + hashlib.sha1(der).hexdigest().upper()]
    )
    store = WindowsCaStore(runner=runner)

    assert store.is_installed(cer) is True


def test_runner_file_not_found_becomes_runtime_error(tmp_path):
    def _missing(argv):
        raise FileNotFoundError(argv)

    store = WindowsCaStore(runner=_missing)

    with pytest.raises(RuntimeError, match="certutil"):
        store.is_installed(_pem_file(tmp_path))