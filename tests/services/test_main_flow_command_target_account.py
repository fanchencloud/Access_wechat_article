"""Task 15：MainFlowCommand.target_account 字段（模型层 + API 层接线）。

target_account 是用户在任务表单填写的公众号标识（微信号或公众号名），
供 Task 16 的 G2 钩子消费。wire 字段 targetAccount（camelCase，对齐
recordLimit 习惯）。归一化复用 _text()：空串/空白 → None。
"""
from __future__ import annotations

import pytest

from src.services.main_flow.main_flow_models import MainFlowCommand, parse_account_identifiers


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


def test_batch_position_defaults_and_normalized():
    assert MainFlowCommand().batch_position == 0
    assert MainFlowCommand(batch_position="2").batch_position == 2
    with pytest.raises(ValueError):
        MainFlowCommand(batch_position=-1)


def test_parse_account_identifiers_single():
    assert parse_account_identifiers("lhktzb") == ["lhktzb"]
    assert parse_account_identifiers("  走进老河口统战  ") == ["走进老河口统战"]


def test_parse_account_identifiers_multiple_separators():
    # 半角逗号、全角逗号、顿号、分号、换行都算分隔符。
    assert parse_account_identifiers("lhktzb,hhttzb") == ["lhktzb", "hhttzb"]
    assert parse_account_identifiers("lhktzb，hhttzb、wxgzh") == ["lhktzb", "hhttzb", "wxgzh"]
    assert parse_account_identifiers("lhktzb；hhttzb\n走进老河口统战") == [
        "lhktzb",
        "hhttzb",
        "走进老河口统战",
    ]


def test_parse_account_identifiers_dedupe_and_drop_empty():
    # 保序去重；空段丢弃；公众号名内的空格保留（不按空白切分）。
    assert parse_account_identifiers("lhktzb, lhktzb ，， hhttzb") == ["lhktzb", "hhttzb"]
    assert parse_account_identifiers("Harvard Review,lhktzb") == ["Harvard Review", "lhktzb"]


def test_parse_account_identifiers_empty():
    assert parse_account_identifiers(None) == []
    assert parse_account_identifiers("") == []
    assert parse_account_identifiers("  ，、；\n ") == []