"""MainFlowCoordinator 批量公众号编排测试。

批量语义（多标识输入）：
- 协调器把命令展开为逐公众号命令（target_account 换为本轮标识、
  batch_position 标记轮次），按序执行；
- 单个公众号失败不中断其余账号；全部失败才整体 failed；部分失败以
  完成态汇报失败清单；
- 单标识或未填标识保持原语义：异常即整体失败；
- 文章数量上限（target_count）是每个公众号各自的上限，跨账号互不占用。
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from threading import Event
from types import SimpleNamespace

from src.services.main_flow.main_flow_coordinator import MainFlowCoordinator
from src.services.main_flow.main_flow_models import (
    MainFlowCommand,
    MainFlowContext,
    SingleArticleReceipt,
)
from src.services.main_flow.main_flow_state import MainFlowState


class FakeTarget:
    def __init__(self, account: str, title: str) -> None:
        self.fingerprint = f"{account}|{title}"
        self.title_raw = title
        self.title_display = title


class FakeBatch:
    def __init__(self, targets, boundary_reached: bool = True) -> None:
        self.targets = tuple(targets)
        self.boundary_reached = boundary_reached


class FakeScanner:
    """每账号返回一篇文章且已到日期边界；指定账号 initialize 时 raise。"""

    def __init__(self, fail_accounts: set[str] | None = None) -> None:
        self.commands: list[MainFlowCommand] = []
        self._fail_accounts = fail_accounts or set()
        self.on_initialize = None  # 钩子：测试里用于设置取消令牌。

    def initialize(self, command):
        self.commands.append(command)
        if self.on_initialize is not None:
            self.on_initialize(command)
        if command.target_account in self._fail_accounts:
            raise RuntimeError(f"定位失败：{command.target_account}")
        return SimpleNamespace(account_name=command.target_account or "手动公众号")

    def scan_visible_targets(self, session):
        account = str(getattr(session, "account_name", "") or "")
        return FakeBatch([FakeTarget(account, f"文章-{account}")])

    def mark_processed(self, session, target) -> None:
        return None

    def scroll_next(self, session) -> bool:
        return False


class MultiArticleScanner(FakeScanner):
    """每账号一次返回 3 篇不同文章且不触发日期边界，便于验证数量上限。"""

    def scan_visible_targets(self, session):
        account = str(getattr(session, "account_name", "") or "")
        return FakeBatch(
            [FakeTarget(account, f"文章-{index}") for index in range(1, 4)],
            boundary_reached=False,
        )


class FakeHandle:
    def __init__(self, index: int, target: FakeTarget) -> None:
        self.handle_id = f"h{index}"
        self.target = target
        self.updates: list = []


class FakeDispatcher:
    """单篇任务立即成功返回（进度计数、前台完成、文章已保存）。"""

    def __init__(self) -> None:
        self.submitted: list[FakeTarget] = []
        self._n = 0

    def submit(self, target, options, context):
        self._n += 1
        handle = FakeHandle(self._n, target)
        self.submitted.append(target)
        return handle

    def wait_foreground_done(self, handle, timeout_seconds=None):
        return self._receipt(handle)

    def wait_finished(self, handle, timeout_seconds=None):
        return self._receipt(handle)

    def poll_updates(self, handle):
        return []

    def cancel(self, handle) -> None:
        return None

    @staticmethod
    def _receipt(handle):
        return SingleArticleReceipt(
            task_id=handle.handle_id,
            target_fingerprint=handle.target.fingerprint,
            status="success",
            phase="finished",
            foreground_done=True,
            progress_counted=True,
            article_saved=True,
            detail_status="success",
        )


def make_context(state: MainFlowState) -> MainFlowContext:
    return MainFlowContext(
        task_id="task-1",
        db_path=Path("."),
        storage_root=Path("."),
        temp_dir=Path("."),
        config_snapshot=None,
        cancel_token=Event(),
        started_at=datetime(2026, 12, 20, 12, 0, 0),
        state=state,
    )


def make_coordinator(
    scanner: FakeScanner,
    dispatcher: FakeDispatcher | None = None,
    trace=None,
):
    return MainFlowCoordinator(
        scanner=scanner,
        dispatcher=dispatcher or FakeDispatcher(),
        trace=trace,
    )


def run(command: MainFlowCommand, scanner: FakeScanner, *, dispatcher=None, trace=None):
    state = MainFlowState(task_id="task-1", target_count=command.target_count)
    context = make_context(state)
    make_coordinator(scanner, dispatcher, trace=trace).run(context, command)
    return state, context


class RecordingTrace:
    """收集协调器 trace 事件；details(name) 取指定事件的 details 列表。"""

    def __init__(self) -> None:
        self.events: list[dict] = []

    def __call__(self, event: dict) -> None:
        self.events.append(event)

    def find(self, name: str) -> list[dict]:
        return [event for event in self.events if event.get("event") == name]

    def details(self, name: str) -> list[dict]:
        return [event.get("details") or {} for event in self.find(name)]


def test_batch_expands_commands_and_completes():
    scanner = FakeScanner()
    state, _context = run(MainFlowCommand(target_account="lhktzb、hhttzb"), scanner)

    # 逐账号命令：标识替换 + 轮次标记。
    assert [command.target_account for command in scanner.commands] == ["lhktzb", "hhttzb"]
    assert [command.batch_position for command in scanner.commands] == [1, 2]
    assert state.snapshot()["status"] == "completed"
    assert state.snapshot()["progressDone"] == 2


def test_batch_first_account_failure_does_not_stop_others():
    scanner = FakeScanner(fail_accounts={"lhktzb"})
    state, _context = run(MainFlowCommand(target_account="lhktzb,hhttzb"), scanner)

    snapshot = state.snapshot()
    assert snapshot["status"] == "completed"
    # 失败清单列出失败账号；成功账号不在清单里。
    assert "1/2" in snapshot["message"]
    assert "lhktzb" in snapshot["message"]
    assert "hhttzb" not in snapshot["message"]
    # 第二个账号照常执行并采集。
    assert [command.target_account for command in scanner.commands] == ["lhktzb", "hhttzb"]
    assert snapshot["progressDone"] == 1


def test_batch_all_accounts_failed_reports_failure():
    scanner = FakeScanner(fail_accounts={"lhktzb", "hhttzb"})
    state, _context = run(MainFlowCommand(target_account="lhktzb,hhttzb"), scanner)

    snapshot = state.snapshot()
    assert snapshot["status"] == "failed"
    assert "lhktzb" in snapshot["message"]


def test_single_identifier_failure_keeps_old_fail_semantics():
    scanner = FakeScanner(fail_accounts={"lhktzb"})
    state, _context = run(MainFlowCommand(target_account="lhktzb"), scanner)

    assert state.snapshot()["status"] == "failed"
    assert len(scanner.commands) == 1


def test_no_identifier_runs_single_manual_pass():
    scanner = FakeScanner()
    state, _context = run(MainFlowCommand(), scanner)

    assert len(scanner.commands) == 1
    assert scanner.commands[0].target_account is None
    assert scanner.commands[0].batch_position == 0
    assert state.snapshot()["status"] == "completed"


def test_cancel_between_accounts_stops_remaining():
    scanner = FakeScanner()
    state = MainFlowState(task_id="task-1", target_count=0)
    context = make_context(state)
    # 第一个账号运行中用户点击停止：第二个账号不再打开。
    scanner.on_initialize = (
        lambda command: context.cancel_token.set()
        if command.batch_position == 1
        else None
    )
    make_coordinator(scanner).run(context, MainFlowCommand(target_account="lhktzb,hhttzb"))

    assert state.snapshot()["status"] == "cancelled"
    assert [command.target_account for command in scanner.commands] == ["lhktzb"]


def test_target_count_limit_applies_per_account():
    scanner = MultiArticleScanner()
    state, _context = run(
        MainFlowCommand(target_count=2, target_account="lhktzb,hhttzb"), scanner
    )

    # 上限按公众号各自计算：两个账号都打开，各采 2 篇，跨账号互不占用。
    assert [command.target_account for command in scanner.commands] == ["lhktzb", "hhttzb"]
    assert state.snapshot()["status"] == "completed"
    assert state.snapshot()["progressDone"] == 4


def test_target_count_limit_stops_single_account_scan():
    scanner = MultiArticleScanner()
    state, _context = run(MainFlowCommand(target_count=1), scanner)

    # 单账号同样生效：达到 1 篇后停止继续分发，即使还有可采文章。
    assert state.snapshot()["status"] == "completed"
    assert state.snapshot()["progressDone"] == 1


def test_batch_run_start_and_success_terminal_trace():
    # 2026-12-20 批量测试复盘：终态结论此前只进 UI 状态不进运行日志。
    trace = RecordingTrace()
    scanner = FakeScanner()
    run(MainFlowCommand(target_account="lhktzb、hhttzb"), scanner, trace=trace)

    assert trace.events[0]["event"] == "batch-run-start"
    assert trace.events[0]["details"]["total"] == 2
    results = trace.details("batch-result")
    assert len(results) == 1
    assert results[0]["status"] == "completed"
    assert "2 个公众号全部成功" in results[0]["message"]


def test_account_failure_trace_includes_account():
    # 失败 trace 带账号：多账号同文案失败不被摘要去重吞掉，用户可归因。
    trace = RecordingTrace()
    scanner = FakeScanner(fail_accounts={"lhktzb"})
    run(MainFlowCommand(target_account="lhktzb,hhttzb"), scanner, trace=trace)

    failed = trace.details("main-flow-failed")
    assert [detail.get("account") for detail in failed] == ["lhktzb"]
    assert "定位失败" in str(failed[0].get("error"))


def test_all_failed_batch_terminal_trace_lists_failures():
    trace = RecordingTrace()
    scanner = FakeScanner(fail_accounts={"lhktzb", "hhttzb"})
    run(MainFlowCommand(target_account="lhktzb,hhttzb"), scanner, trace=trace)

    results = trace.details("batch-result")
    assert len(results) == 1
    assert results[0]["status"] == "failed"
    assert "全部失败" in results[0]["message"]
    assert "lhktzb" in results[0]["message"]
    assert "hhttzb" in results[0]["message"]


def test_partial_failure_terminal_trace():
    trace = RecordingTrace()
    scanner = FakeScanner(fail_accounts={"lhktzb"})
    run(MainFlowCommand(target_account="lhktzb,hhttzb"), scanner, trace=trace)

    results = trace.details("batch-result")
    assert len(results) == 1
    assert results[0]["status"] == "partial"
    assert "1/2" in results[0]["message"]
    assert "lhktzb" in results[0]["message"]


def test_cancel_terminal_trace():
    trace = RecordingTrace()
    scanner = FakeScanner()
    state = MainFlowState(task_id="task-1", target_count=0)
    context = make_context(state)
    scanner.on_initialize = (
        lambda command: context.cancel_token.set()
        if command.batch_position == 1
        else None
    )
    make_coordinator(scanner, trace=trace).run(
        context, MainFlowCommand(target_account="lhktzb,hhttzb")
    )

    assert state.snapshot()["status"] == "cancelled"
    assert trace.details("batch-result")[0]["status"] == "cancelled"


class CloseRecordingScanner(FakeScanner):
    """记录扫描器 close_home 钩子调用（账号采集结束关闭主页窗口）。"""

    def __init__(self, fail_accounts: set[str] | None = None) -> None:
        super().__init__(fail_accounts=fail_accounts)
        self.closed: list = []

    def close_home(self, session) -> None:
        self.closed.append(session)


def test_close_home_hook_runs_for_every_account():
    scanner = CloseRecordingScanner()
    run(MainFlowCommand(target_account="lhktzb,hhttzb"), scanner)

    # 每个账号采集完成后各关闭一次主页窗口。
    assert len(scanner.closed) == 2


def test_close_home_hook_skipped_when_initialize_fails():
    scanner = CloseRecordingScanner(fail_accounts={"lhktzb"})
    run(MainFlowCommand(target_account="lhktzb,hhttzb"), scanner)

    # 失败账号 initialize 抛异常、没有会话可关；成功账号照常关闭。
    assert len(scanner.closed) == 1


def test_close_home_failure_does_not_break_run():
    class FailingCloseScanner(CloseRecordingScanner):
        def close_home(self, session) -> None:
            raise RuntimeError("窗口关闭失败")

    scanner = FailingCloseScanner()
    trace = RecordingTrace()
    state, _context = run(
        MainFlowCommand(target_account="lhktzb,hhttzb"), scanner, trace=trace
    )

    # 关闭失败只记日志，采集结果不受影响。
    assert state.snapshot()["status"] == "completed"
    assert [detail.get("error") for detail in trace.details("home-close-failed")] == [
        "窗口关闭失败",
        "窗口关闭失败",
    ]