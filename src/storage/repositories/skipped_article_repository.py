from __future__ import annotations

from src.storage.repositories.article_repository import (
    _escape_like,
    _normalize_title_for_lookup,
)


class SkippedArticleRepository:
    """跳过记录表读写：无可保存正文的文章（分享/链接类）记录后不再重复采集。

    标题匹配复用 awa_public_articles 已采集校验的归一化与 LIKE 转义规则
    （直接导入 article_repository 的私有助手，保证两侧口径永远一致）。
    """

    def __init__(self, connection: object) -> None:
        self.connection = connection

    def record_skip(
        self,
        *,
        account_name: str,
        article_title: str,
        published_date: str = "",
        article_link: str = "",
        skip_reason: str = "",
    ) -> bool:
        """写入一条跳过记录；同账号同标题重复写入只刷新内容与时间。

        账号或标题为空时不记录（缺少去重键），返回是否写入。
        """
        account = str(account_name or "").strip()
        title = str(article_title or "").strip()
        if not account or not title:
            return False
        self.connection.execute(
            """
            INSERT INTO awa_skipped_articles
                (account_name, article_title, published_date, article_link, skip_reason)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT (account_name, article_title)
            DO UPDATE SET
                published_date = excluded.published_date,
                article_link = excluded.article_link,
                skip_reason = excluded.skip_reason,
                updated_time = datetime('now', 'localtime')
            """,
            (
                account,
                title,
                str(published_date or "").strip(),
                str(article_link or "").strip(),
                str(skip_reason or "").strip(),
            ),
        )
        return True

    def find_match(
        self,
        *,
        account_name: str,
        title_fragment: str,
        published_date: str = "",
    ) -> dict[str, object] | None:
        """按账号 + 日期前缀 + 归一化标题片段包含查找跳过记录。

        判定口径与 ArticleRepository.find_by_account_date_and_title_fragment
        一致：卡片标题与入库标题只差全角/半角标点时也能命中。
        """
        normalized_title = _normalize_title_for_lookup(title_fragment)
        if not normalized_title:
            return None
        account = str(account_name or "").strip()
        if not account:
            return None
        conditions = ["account_name = ?"]
        params: list[object] = [account]
        normalized_date = str(published_date or "").strip()
        if normalized_date:
            conditions.append("published_date LIKE ? ESCAPE '!'")
            params.append(f"{_escape_like(normalized_date)}%")
        rows = self.connection.execute(
            f"""
            SELECT *
            FROM awa_skipped_articles
            WHERE {' AND '.join(conditions)}
            ORDER BY id DESC
            """,
            tuple(params),
        ).fetchall()
        for row in rows:
            row_title = _normalize_title_for_lookup(str(row["article_title"] or ""))
            if normalized_title in row_title:
                return dict(row)
        return None


__all__ = ["SkippedArticleRepository"]