"""ProxySnapshot.raw：Windows wire 兼容 + 带 raw 往返相等。"""
from __future__ import annotations

from src.modules.proxy.proxy_state import ProxySnapshot


def test_to_dict_without_raw_matches_legacy_shape() -> None:
    snap = ProxySnapshot(
        enabled=True,
        server="http=127.0.0.1:18000",
        bypass="localhost",
        auto_config_url="",
    )
    assert snap.to_dict() == {
        "enabled": True,
        "server": "http=127.0.0.1:18000",
        "bypass": "localhost",
        "auto_config_url": "",
    }


def test_to_dict_from_dict_round_trip_with_raw() -> None:
    raw = {
        "mode": "manual",
        "pac_url": "",
        "http": {"host": "127.0.0.1", "port": 18000},
        "https": {"host": "127.0.0.1", "port": 18000},
        "socks": {"host": "", "port": 0},
        "ignore_hosts": ["localhost"],
    }
    snap = ProxySnapshot(enabled=True, server="x", bypass="y", auto_config_url="z", raw=raw)
    restored = ProxySnapshot.from_dict(snap.to_dict())
    assert restored == snap
    assert restored.raw == raw