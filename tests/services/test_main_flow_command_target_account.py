"""Task 15：MainFlowCommand.target_account 字段（模型层 + API 层接线）。

target_account 是用户在任务表单填写的公众号标识（微信号或公众号名），
供 Task 16 的 G2 钩子消费。wire 字段 targetAccount（camelCase，对齐
recordLimit 习惯）。归一化复用 _text()：空串/空白 → None。
"""
from __future__ import annotations

from src.services.main_flow.main_flow_models import MainFlowCommand


def test_target_account_defaults_none():
    assert MainFlowCommand().target_account is None


def test_target_account_normalized():
    assert MainFlowCommand(target_account="  lhktzb  ").target_account == "lhktzb"
    assert MainFlowCommand(target_account="   ").target_account is None


def test_from_payload_parses_target_account():
    command = MainFlowCommand.from_payload(
        {"recordLimit": 5, "targetAccount": "  lhktzb  "}
    )
    assert command.target_account == "lhktzb"


def test_from_payload_target_account_absent_is_none():
    command = MainFlowCommand.from_payload({"recordLimit": 5})
    assert command.target_account is None