"""atspi_ops 纯函数：duck-typed 节点遍历/序列化，venv 内无 gi 也能导入。"""
from __future__ import annotations

from src.modules.window.atspi_ops import find_first, serialize_node


class FakeNode:
    def __init__(self, role, name, rect=(), actions=None, text="", children=None):
        self.role = role
        self.name = name
        self.rect = rect
        self.actions = actions or []
        self.text = text
        self.children = children or []


def test_serialize_node_with_fake() -> None:
    node = FakeNode(role="push button", name="重新加载", rect=(1, 2, 3, 4), actions=["press"])
    assert serialize_node(node) == {
        "role": "push button",
        "name": "重新加载",
        "rect": [1, 2, 3, 4],
        "actions": ["press"],
        "text": "",
        "children": [],
    }


def test_find_first_matches_role_and_name() -> None:
    tree = FakeNode(
        role="frame",
        name="公众号",
        children=[
            FakeNode(role="push button", name="搜索"),
            FakeNode(
                role="push button",
                name="重新加载",
                children=[FakeNode(role="static", name="占位")],
            ),
        ],
    )
    assert find_first(tree, role="push button", name_contains="重新加载").name == "重新加载"
    assert find_first(tree, role="push button", name_contains="不存在") is None