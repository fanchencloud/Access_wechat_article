"""atspi_ops.py 的项目侧子进程封装。

venv 永不导入 gi（计划 Global Constraint）：所有 AT-SPI 操作经子进程
（系统 python + /usr/bin/python3 可导入 gi 的解释器）执行 atspi_ops.py。
"""
from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

ATSPI_OPS_PATH = Path(__file__).resolve().parent / "atspi_ops.py"


class AtspiBridgeError(RuntimeError):
    """atspi_ops 子进程失败/超时/输出不可解析，或系统 python 不可用。"""


def _default_probe(exe: str) -> bool:
    try:
        proc = subprocess.run([exe, "-c", "import gi"], capture_output=True, timeout=10)
    except Exception:
        return False
    return proc.returncode == 0


def resolve_system_python(probe: Callable[[str], bool] | None = None) -> str:
    """atspi_ops.py 需要带 gi 的解释器；probe 可注入以便测试。"""
    check = probe if probe is not None else _default_probe
    if check("/usr/bin/python3"):
        return "/usr/bin/python3"
    if check(sys.executable):
        return sys.executable
    raise AtspiBridgeError(
        "gi 不可用：atspi_ops.py 需在带 gi 的 python 下运行；"
        "请先安装系统依赖：sudo apt install python3-gi gir1.2-atspi-2.0"
    )


def atspi_call(
    op: str, args: Mapping[str, Any] | None = None, timeout: float = 15.0
) -> Any:
    python = resolve_system_python()
    argv = [
        python,
        str(ATSPI_OPS_PATH),
        op,
        json.dumps(dict(args or {}), ensure_ascii=False),
    ]
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise AtspiBridgeError(f"atspi_ops {op} 超时（{timeout}s）") from exc
    if proc.returncode != 0:
        raise AtspiBridgeError(
            f"atspi_ops {op} 失败（exit {proc.returncode}）：{proc.stderr.strip()[:200]}"
        )
    out = proc.stdout.strip()
    try:
        return json.loads(out)
    except json.JSONDecodeError as exc:
        raise AtspiBridgeError(f"atspi_ops {op} 输出非 JSON：{out[:200]}") from exc