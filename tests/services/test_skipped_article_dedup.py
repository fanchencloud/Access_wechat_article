"""无可保存正文文章的跳过记录：建表迁移、仓库匹配口径、预检去重接线。"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from src.services.capture.collected_article_lookup_service import (
    CollectedArticleLookupService,
)
from src.services.runtime.database_write_coordinator import DatabaseWriteCoordinator
from src.services.task.initial_content_storage_huey_service import (
    InitialContentStorageHueyService,
    InitialContentStorageTaskOptions,
)
from src.storage.repositories.skipped_article_repository import SkippedArticleRepository
from src.storage.sqlite.connection import sqlite_connection
from src.storage.sqlite.database_initializer import DatabaseInitializer


PROJECT_ROOT = Path(__file__).resolve().parents[2]
SCHEMA_SQL_PATH = PROJECT_ROOT / "data/sql/create_script/create_awa_v2_1.sql"


def _schema_sql() -> str:
    return SCHEMA_SQL_PATH.read_text(encoding="utf-8")


@pytest.fixture()
def database_path(tmp_path):
    return DatabaseInitializer().initialize(tmp_path / "db.sqlite3", _schema_sql())


def _fake_self(database_path) -> SimpleNamespace:
    return SimpleNamespace(
        _database_path=database_path,
        _lookup_service=CollectedArticleLookupService(),
        _write_coordinator=DatabaseWriteCoordinator(),
    )


def test_initialize_creates_auxiliary_table(database_path):
    with sqlite_connection(database_path, write=False) as connection:
        row = connection.execute(
            """
            SELECT name FROM sqlite_master
            WHERE type = 'table' AND name = 'awa_skipped_articles'
            """
        ).fetchone()
    assert row is not None


def test_reinitialize_preserves_data_and_auxiliary_table(tmp_path):
    database_path = DatabaseInitializer().initialize(tmp_path / "db.sqlite3", _schema_sql())
    with sqlite_connection(database_path) as connection:
        SkippedArticleRepository(connection).record_skip(
            account_name="测试账号", article_title="标题"
        )
    again = DatabaseInitializer().initialize(database_path, _schema_sql())
    assert again == database_path
    with sqlite_connection(database_path, write=False) as connection:
        count = connection.execute(
            "SELECT COUNT(*) FROM awa_skipped_articles"
        ).fetchone()[0]
    assert count == 1


def test_record_skip_requires_account_and_title(database_path):
    with sqlite_connection(database_path) as connection:
        repo = SkippedArticleRepository(connection)
        assert repo.record_skip(account_name="", article_title="标题") is False
        assert repo.record_skip(account_name="账号", article_title="  ") is False
        count = connection.execute(
            "SELECT COUNT(*) FROM awa_skipped_articles"
        ).fetchone()[0]
    assert count == 0


def test_record_skip_upserts_single_row(database_path):
    with sqlite_connection(database_path) as connection:
        repo = SkippedArticleRepository(connection)
        assert (
            repo.record_skip(
                account_name="测试账号",
                article_title="标题",
                article_link="https://mp.weixin.qq.com/s/a",
            )
            is True
        )
        assert (
            repo.record_skip(
                account_name="测试账号",
                article_title="标题",
                article_link="https://mp.weixin.qq.com/s/b",
                skip_reason="no_valid_body",
            )
            is True
        )
        count = connection.execute(
            "SELECT COUNT(*) FROM awa_skipped_articles"
        ).fetchone()[0]
        row = repo.find_match(account_name="测试账号", title_fragment="标题")
    assert count == 1
    assert row is not None
    assert row["article_link"] == "https://mp.weixin.qq.com/s/b"
    assert row["skip_reason"] == "no_valid_body"


def test_find_match_normalizes_title_and_requires_date_prefix(database_path):
    with sqlite_connection(database_path) as connection:
        repo = SkippedArticleRepository(connection)
        repo.record_skip(
            account_name="测试账号",
            article_title="智影无界·创见全球｜第二期揭牌仪式",
            published_date="2026-12-18",
        )
        # 全角竖线 vs 半角竖线：NFKC 归一化后应命中。
        assert (
            repo.find_match(
                account_name="测试账号",
                title_fragment="智影无界·创见全球|第二期",
                published_date="2026-12-18",
            )
            is not None
        )
        # 片段包含即命中。
        assert (
            repo.find_match(account_name="测试账号", title_fragment="创见全球") is not None
        )
        # 日期前缀不匹配则不命中；日期为空时不加日期条件。
        assert (
            repo.find_match(
                account_name="测试账号", title_fragment="创见全球", published_date="2026-12-19"
            )
            is None
        )
        assert repo.find_match(account_name="测试账号", title_fragment="创见全球") is not None
        # 账号不同不命中。
        assert (
            repo.find_match(account_name="其它账号", title_fragment="创见全球") is None
        )


def test_find_skip_match_tolerates_missing_auxiliary_table(tmp_path):
    raw_database = tmp_path / "raw.sqlite3"
    with sqlite_connection(raw_database) as connection:
        connection.executescript(_schema_sql())
    assert (
        CollectedArticleLookupService().find_skip_match(
            database_path=raw_database,
            account_name="测试账号",
            title_fragment="标题",
        )
        is None
    )


def test_record_skipped_article_helper_writes_row(database_path):
    fake = _fake_self(database_path)
    InitialContentStorageHueyService._record_skipped_article(
        fake,
        account_name="测试账号",
        records=[
            {"rawTitle": "分享文章标题", "publishedDate": "2026-12-18"},
        ],
        article_link="https://mp.weixin.qq.com/s/abc",
    )
    with sqlite_connection(database_path, write=False) as connection:
        row = SkippedArticleRepository(connection).find_match(
            account_name="测试账号",
            title_fragment="分享文章标题",
            published_date="2026-12-18",
        )
    assert row is not None
    assert row["article_link"] == "https://mp.weixin.qq.com/s/abc"
    assert row["skip_reason"] == "no_valid_body"


def test_record_skipped_article_helper_swallows_database_errors(tmp_path):
    # 数据库不可用/表缺失时静默吞掉：记录跳过失败不影响本次任务。
    fake = SimpleNamespace(
        _database_path=tmp_path / "missing" / "db.sqlite3",
        _write_coordinator=DatabaseWriteCoordinator(),
    )
    InitialContentStorageHueyService._record_skipped_article(
        fake,
        account_name="测试账号",
        records=[{"title": "标题"}],
    )
    # 账号或标题缺失时不记录，也不报错。
    with_ok = _fake_self(_init_plain_database(tmp_path))
    InitialContentStorageHueyService._record_skipped_article(
        with_ok,
        account_name="  ",
        records=[{"title": "标题"}],
    )


def _init_plain_database(tmp_path) -> Path:
    return DatabaseInitializer().initialize(tmp_path / "plain.sqlite3", _schema_sql())


def test_apply_collected_lookup_deduplicates_skip_record(database_path):
    fake = _fake_self(database_path)
    options = InitialContentStorageTaskOptions(
        account_name="测试账号",
        card={"rawTitle": "分享文章标题"},
        skip_collected_records=True,
    )
    result = {
        "ok": True,
        "records": [{"rawTitle": "分享文章标题", "publishedDate": "2026-12-18"}],
        "items": [],
    }
    first = InitialContentStorageHueyService._apply_collected_lookup(
        fake, result, options
    )
    assert first["status"] == "ready-to-continue"

    with sqlite_connection(database_path) as connection:
        SkippedArticleRepository(connection).record_skip(
            account_name="测试账号",
            article_title="分享文章标题",
            published_date="2026-12-18",
        )
    second = InitialContentStorageHueyService._apply_collected_lookup(
        fake, result, options
    )
    assert second["status"] == "skipped-collected"
    assert "跳过" in second["message"]
    assert second["ok"] is True