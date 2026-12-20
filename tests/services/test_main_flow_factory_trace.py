"""main_flow_factory 摘要 trace 映射测试（账号归因、去重重置、批量终态行）。

2026-12-20 批量测试复盘：两个账号以相同错误文案失败时，第二条摘要行被
去重吞掉（dedupe_key 不含账号）；批量终态（全部失败/部分成功/全部成功）
只进 UI 状态从不写运行日志；automator 内部失败原因（哪个环节超时）只写
模块日志，runtime 日志看不到。本文件钉死修复后的行为。
"""
from __future__ import annotations

from src.services.main_flow.main_flow_factory import _build_trace


class FakeRuntimeLogger:
    def __init__(self) -> None:
        self.details: list[tuple[str, str]] = []
        self.summaries: list[tuple[str, str]] = []

    def write_detail(self, level, message, **kwargs) -> None:
        self.details.append((level, message))

    def write_summary(self, level, message, **kwargs) -> None:
        self.summaries.append((level, message))


def test_per_account_failure_summaries_are_not_deduped():
    logger = FakeRuntimeLogger()
    trace = _build_trace(logger)

    for account in ("gh_9cad6addc1ba", "bjwrsa"):
        trace(
            {
                "event": "main-flow-failed",
                "details": {"error": "自动打开公众号失败", "account": account},
            }
        )

    assert [message for _level, message in logger.summaries] == [
        "主流程异常「gh_9cad6addc1ba」：自动打开公众号失败",
        "主流程异常「bjwrsa」：自动打开公众号失败",
    ]


def test_same_failure_twice_in_one_run_is_deduped():
    logger = FakeRuntimeLogger()
    trace = _build_trace(logger)
    event = {"event": "main-flow-failed", "details": {"error": "失败", "account": "bjwrsa"}}

    trace(event)
    trace(event)

    assert len(logger.summaries) == 1


def test_batch_run_start_clears_summary_dedup():
    logger = FakeRuntimeLogger()
    trace = _build_trace(logger)
    event = {"event": "main-flow-failed", "details": {"error": "失败", "account": "bjwrsa"}}

    trace(event)
    trace({"event": "batch-run-start", "details": {"total": 2, "task_id": "task-1"}})
    trace(event)

    # batch-run-start 自身不产摘要行；新一轮相同文案重新落日志。
    assert [message for _level, message in logger.summaries] == [
        "主流程异常「bjwrsa」：失败",
        "主流程异常「bjwrsa」：失败",
    ]


def test_auto_open_diagnostics_summary_routing():
    logger = FakeRuntimeLogger()
    trace = _build_trace(logger)

    trace(
        {
            "event": "auto-open-diagnostics",
            "message": "未找到微信主窗口",
            "details": {"level": "warning", "account": "bjwrsa"},
        }
    )
    trace(
        {
            "event": "auto-open-diagnostics",
            "message": "搜一搜结果未就绪，重试输入与行点击",
            "details": {"level": "info", "account": "bjwrsa"},
        }
    )

    # warning 进摘要（带账号前缀），info 仅详情日志。
    assert [message for _level, message in logger.summaries] == [
        "自动打开「bjwrsa」：未找到微信主窗口"
    ]
    assert len(logger.details) == 2


def test_batch_result_terminal_lines_and_levels():
    logger = FakeRuntimeLogger()
    trace = _build_trace(logger)

    trace(
        {
            "event": "batch-result",
            "details": {
                "status": "failed",
                "message": "主流程结束：2 个公众号全部失败；a：x；b：y",
            },
        }
    )
    trace(
        {
            "event": "batch-result",
            "details": {"status": "partial", "message": "主流程完成：1/2 个公众号成功；失败：a：x"},
        }
    )
    trace(
        {
            "event": "batch-result",
            "details": {"status": "completed", "message": "主流程结束：2 个公众号全部成功"},
        }
    )

    assert [level for level, _message in logger.summaries] == ["WARN", "WARN", "INFO"]
    assert "全部失败" in logger.summaries[0][1]