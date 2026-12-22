from __future__ import annotations

from dataclasses import dataclass, replace as dataclass_replace
from pathlib import Path
import time
from typing import Any, Callable

from .main_flow_models import (
    MainFlowCommand,
    MainFlowContext,
    SingleArticleOptions,
    SingleArticleReceipt,
    parse_account_identifiers,
)


@dataclass(slots=True)
class _AccountOutcome:
    """单公众号扫描结果；终态判定留给协调器（批量需跨账号聚合）。"""

    error: Exception | None = None
    article_error_reported: bool = False
    error_count_before_post: int = 0
    error_count_after_post: int = 0


class MainFlowCoordinator:
    """把主页扫描和单篇任务按安全顺序串联起来。"""

    def __init__(
        self,
        *,
        scanner: Any,
        dispatcher: Any,
        sleep: Callable[[float], None] = time.sleep,
        foreground_timeout_seconds: float = 120.0,
        post_task_timeout_seconds: float = 300.0,
        trace: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self._scanner = scanner
        self._dispatcher = dispatcher
        self._sleep = sleep
        self._foreground_timeout_seconds = max(0.1, float(foreground_timeout_seconds))
        self._post_task_timeout_seconds = max(0.1, float(post_task_timeout_seconds))
        self._trace = trace

    def run(self, context: MainFlowContext | Any, command: MainFlowCommand) -> None:
        """主流程入口：多公众号标识时按序逐个自动打开并采集。

        批量语义：单个公众号失败不中断其余账号，全部失败才整体 failed，
        部分失败以完成态汇报失败清单。单标识或未填标识保持原语义：
        异常即整体失败。文章数量上限（target_count）是每个公众号各自
        的采集上限，跨账号互不占用；0 表示不限。
        """
        state = context.state
        if str(state.snapshot().get("status")) in {"idle", "starting"}:
            state.start()
        commands = _account_commands(command)
        total = len(commands)
        failures: list[str] = []
        # 每轮运行开始：摘要日志去重记忆在此清空（见 main_flow_factory），
        # 详情日志留一条运行边界便于对账。
        self._trace_event(
            "batch-run-start",
            total=total,
            task_id=str(getattr(context, "task_id", "") or ""),
        )
        for index, account_command in enumerate(commands, start=1):
            if context.cancel_token.is_set():
                break
            # 数量上限按公众号各自计算：不再因前一账号达到上限而跳过后续账号。
            announce = (
                self._account_announcer(state, index, total, account_command.target_account)
                if total > 1
                else None
            )
            outcome = self._scan_account(context, account_command, announce=announce)
            error = outcome.error
            if error is None:
                continue
            self._trace_event(
                "account-failed",
                account=account_command.target_account,
                error=str(error),
            )
            if total == 1:
                # 单账号：保持原语义——取消优先，否则整体失败。
                if context.cancel_token.is_set():
                    state.cancel()
                else:
                    state.fail(
                        f"主流程异常：{type(error).__name__}: {error}",
                        count_error=(
                            not outcome.article_error_reported
                            and outcome.error_count_after_post
                            == outcome.error_count_before_post
                        ),
                    )
                return
            failures.append(f"{account_command.target_account or '手动主页'}：{error}")

        if context.cancel_token.is_set():
            self._trace_event(
                "batch-result",
                status="cancelled",
                message="主流程已停止",
                total=total,
                failures=failures,
            )
            state.cancel()
        elif total > 1 and len(failures) == total:
            self._trace_event(
                "batch-result",
                status="failed",
                message=f"主流程结束：{total} 个公众号全部失败；{'；'.join(failures)}",
                total=total,
                failures=failures,
            )
            state.fail(f"主流程异常：{failures[0]}", count_error=False)
        elif failures:
            message = (
                f"主流程完成：{total - len(failures)}/{total} 个公众号成功；"
                f"失败：{'；'.join(failures)}"
            )
            self._trace_event(
                "batch-result",
                status="partial",
                message=message,
                total=total,
                failures=failures,
            )
            state.complete(message)
        elif state.snapshot().get("status") not in {"failed", "cancelled"}:
            if total > 1:
                message = f"主流程结束：{total} 个公众号全部成功"
            else:
                message = "主流程结束：公众号采集完成"
            self._trace_event(
                "batch-result",
                status="completed",
                message=message,
                total=total,
                failures=failures,
            )
            state.complete()

    def _scan_account(
        self,
        context: MainFlowContext | Any,
        command: MainFlowCommand,
        *,
        announce: Callable[[str], None] | None = None,
    ) -> _AccountOutcome:
        """扫描并分发单个公众号；异常记入 outcome，不触碰终态。"""
        state = context.state
        notify = announce if callable(announce) else (
            lambda action: self._set_action(state, action)
        )
        handles: list[Any] = []
        handled_fingerprints: set[str] = set()
        session: Any | None = None
        flow_error: Exception | None = None
        article_error_reported = False
        outcome = _AccountOutcome()
        # 每个公众号各自的数量上限：以本账号开始时的进度为基线取差值。
        start_progress_done = int(state.snapshot().get("progressDone") or 0)
        try:
            notify("正在定位公众号主页")
            session = self._scanner.initialize(command)
            account_name = str(getattr(session, "account_name", "") or "").strip()
            if account_name:
                state.set_account_name(account_name)

            while not context.cancel_token.is_set():
                if _account_limit_reached(
                    state, start_progress_done, command.target_count
                ):
                    break
                notify("正在识别文章卡片")
                batch = self._scanner.scan_visible_targets(session)
                dispatched = False
                for target in tuple(getattr(batch, "targets", ()) or ()):
                    if context.cancel_token.is_set():
                        break
                    if target.fingerprint in handled_fingerprints:
                        continue
                    if _account_limit_reached(
                        state, start_progress_done, command.target_count
                    ):
                        break
                    handled_fingerprints.add(target.fingerprint)
                    state.set_task_info(target.title_raw or target.title_display)
                    options = SingleArticleOptions(
                        skip_collected_records=command.skip_collected_records,
                        collect_article_detail=True,
                        collect_comments=command.collect_comments,
                        archive_offline=command.archive_offline,
                        offline_archive_mode=command.offline_archive_mode,
                    )
                    notify("正在分发单篇任务")
                    handle = self._dispatcher.submit(target, options, context)
                    handles.append(handle)
                    dispatched = True
                    notify("正在等待文章标签关闭")
                    try:
                        foreground = self._wait_foreground_done(
                            handle,
                            context=context,
                        )
                    except Exception as exc:
                        state.handle_receipt(
                            SingleArticleReceipt(
                                task_id=str(getattr(handle, "handle_id", "")),
                                target_fingerprint=target.fingerprint,
                                status="failed",
                                phase="foreground",
                                error_stage="foreground",
                                error_detail=str(exc),
                                message="前台阶段未返回安全回执",
                            )
                        )
                        article_error_reported = True
                        self._trace_event("foreground-timeout", target=target, error=str(exc))
                        raise

                    state.handle_receipt(foreground)
                    self._drain_updates(handle, state)
                    self._scanner.mark_processed(session, target)
                    if not foreground.foreground_done:
                        raise RuntimeError("单篇任务未确认主页可以继续")
                    if command.single_task_interval_seconds > 0:
                        self._sleep(command.single_task_interval_seconds)

                if context.cancel_token.is_set() or _account_limit_reached(
                    state, start_progress_done, command.target_count
                ):
                    break
                if bool(getattr(batch, "boundary_reached", False)):
                    break
                notify("正在滚动主页")
                if not self._scanner.scroll_next(session):
                    break
                if not dispatched:
                    # 空屏仍然允许扫描器执行下一次滚动；不在协调器中读取 UIA。
                    continue

        except Exception as exc:
            flow_error = exc
            # 摘要带账号：批量模式多账号同文案失败不被去重吞掉（见工厂）。
            self._trace_event(
                "main-flow-failed",
                error=str(exc),
                account=str(command.target_account or "手动主页"),
            )
        finally:
            notify("正在清理运行资源")
            should_cancel = flow_error is not None or context.cancel_token.is_set()
            if should_cancel:
                self._cancel_handles(handles)
            error_count_before = int(state.snapshot().get("errorCount") or 0)
            self._wait_post_tasks(handles, state, context)
            self._close_home_session(session, command)
            outcome.error = flow_error
            outcome.article_error_reported = article_error_reported
            outcome.error_count_before_post = error_count_before
            outcome.error_count_after_post = int(state.snapshot().get("errorCount") or 0)
        return outcome

    def _close_home_session(self, session: Any, command: MainFlowCommand) -> None:
        """该公众号采集任务结束后关闭其主页窗口；失败只记日志，不影响采集结果。

        是否关闭由扫描器决定（只关自动打开的主页，手动打开的保留）；
        扫描器替身没有 close_home 时直接跳过。
        """

        if session is None:
            return
        close_home = getattr(self._scanner, "close_home", None)
        if not callable(close_home):
            return
        try:
            close_home(session)
        except Exception as exc:
            self._trace_event(
                "home-close-failed",
                account=str(command.target_account or "手动主页"),
                error=str(exc),
            )

    def _account_announcer(
        self,
        state: Any,
        index: int,
        total: int,
        identifier: str | None,
    ) -> Callable[[str], None]:
        """批量模式动作播报：带「公众号 i/N」前缀，便于用户分辨进度。"""

        label = identifier or "手动主页"

        def announce(action: str) -> None:
            body = action[2:] if action.startswith("正在") else action
            text = f"正在处理公众号 {index}/{total}「{label}」：{body}"
            state.set_action(text)
            self._trace_event("action", action=text)

        return announce

    def _wait_post_tasks(self, handles: list[Any], state: Any, context: Any) -> None:
        for handle in handles:
            try:
                final = self._dispatcher.wait_finished(
                    handle,
                    timeout_seconds=self._post_task_timeout_seconds,
                )
                state.handle_receipt(final)
                self._drain_updates(handle, state)
            except Exception as exc:
                target = getattr(handle, "target", None)
                fingerprint = str(getattr(target, "fingerprint", "") or "")
                if fingerprint:
                    state.handle_receipt(
                        SingleArticleReceipt(
                            task_id=str(getattr(handle, "handle_id", "")),
                            target_fingerprint=fingerprint,
                            status="failed",
                            phase="finished",
                            error_stage="post_task",
                            error_detail=str(exc),
                            message="后置任务等待失败",
                        )
                    )
                if context.cancel_token.is_set():
                    self._dispatcher.cancel(handle)

    def _cancel_handles(self, handles: list[Any]) -> None:
        cancel = getattr(self._dispatcher, "cancel", None)
        if not callable(cancel):
            return
        for handle in handles:
            try:
                cancel(handle)
            except Exception:
                continue

    def _wait_foreground_done(
        self,
        handle: Any,
        *,
        context: MainFlowContext | Any,
    ) -> Any:
        """以短轮询等待前台回执，使用户停止可以及时打断等待。"""

        deadline = time.monotonic() + self._foreground_timeout_seconds
        while True:
            if context.cancel_token.is_set():
                self._cancel_handles([handle])
                raise RuntimeError("主流程已请求停止")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("单篇任务未在规定时间返回前台回执")
            try:
                return self._dispatcher.wait_foreground_done(
                    handle,
                    timeout_seconds=min(0.2, remaining),
                )
            except TimeoutError:
                if context.cancel_token.is_set():
                    self._cancel_handles([handle])
                    raise RuntimeError("主流程已请求停止")
                if time.monotonic() >= deadline:
                    raise

    def _drain_updates(self, handle: Any, state: Any) -> None:
        poll = getattr(self._dispatcher, "poll_updates", None)
        updates = poll(handle) if callable(poll) else list(getattr(handle, "updates", ()) or ())
        for update in updates:
            receipt = getattr(update, "to_receipt", None)
            if callable(receipt):
                state.handle_receipt(receipt())

    def _set_action(self, state: Any, action: str) -> None:
        state.set_action(action)
        self._trace_event("action", action=action)

    def _trace_event(self, event: str, **details: Any) -> None:
        if self._trace is None:
            return
        try:
            self._trace({"event": event, "details": details})
        except Exception:
            return


def _account_commands(command: MainFlowCommand) -> list[MainFlowCommand]:
    """把命令展开为逐公众号命令序列；未填标识时保持单命令原样。"""

    identifiers = parse_account_identifiers(command.target_account)
    if not identifiers:
        return [command]
    return [
        dataclass_replace(command, target_account=identifier, batch_position=index)
        for index, identifier in enumerate(identifiers, start=1)
    ]


def _account_limit_reached(
    state: Any, start_progress_done: int, target_count: int
) -> bool:
    """本账号采集数是否已达上限：目标数按公众号各自计算，取进度差值。

    start_progress_done 为本账号开始前 state 的 progressDone 基线；
    差值语义保留了原有计数口径（去重跳过不计，失败计入）。
    """
    if int(target_count) <= 0:
        return False
    snapshot = state.snapshot()
    done = int(snapshot.get("progressDone") or 0)
    return done - int(start_progress_done) >= int(target_count)


__all__ = ["MainFlowCoordinator"]
