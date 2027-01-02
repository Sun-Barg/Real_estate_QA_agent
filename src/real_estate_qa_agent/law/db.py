"""법령 표(schema.sql)에 넣고 읽는다."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import fields
from importlib.resources import files
from itertools import groupby

import psycopg
from psycopg import sql

from .parse import Article, Law

# 열의 이름과 차례는 Law와 Article의 칸에서 그대로 가져온다.
_LAW_COLUMNS = [field.name for field in fields(Law) if field.name != "articles"]
_ARTICLE_COLUMNS = [field.name for field in fields(Article)]


def replace_laws(conn: psycopg.Connection, laws: Sequence[Law]) -> None:
    """두 표를 지우고 laws로 다시 만든다. 도중에 오류가 나면 전에 넣은 것이 그대로 남는다."""
    with conn.transaction(), conn.cursor() as cur:
        cur.execute(files(__package__).joinpath("schema.sql").read_text(encoding="utf-8"))
        cur.executemany(_insert("law", _LAW_COLUMNS), [_values(law, _LAW_COLUMNS) for law in laws])
        cur.executemany(
            _insert("law_article", ["law_id", *_ARTICLE_COLUMNS]),
            [[law.law_id, *_values(article, _ARTICLE_COLUMNS)] for law in laws for article in law.articles],
        )


def read_laws(conn: psycopg.Connection) -> list[Law]:
    """넣은 법령 전부. 법령은 이름 차례, 조문은 번호 차례다. 한 문장으로 읽어, 읽는 사이에 표가 바뀌어도 섞이지 않는다."""
    rows = conn.execute(
        sql.SQL("SELECT {}, {} FROM law JOIN law_article USING (law_id) ORDER BY law.name, jo").format(
            _names(_LAW_COLUMNS, "law"), _names(_ARTICLE_COLUMNS, "law_article")
        )
    )
    split = len(_LAW_COLUMNS)
    return [
        Law(*head, articles=tuple(Article(*map(_from_array, row[split:])) for row in group))
        for head, group in groupby(rows, key=lambda row: row[:split])
    ]


def _values(item: Law | Article, columns: Sequence[str]) -> list[object]:
    """행 하나. psycopg는 튜플이 아니라 리스트를 배열로 보낸다."""
    values = [getattr(item, name) for name in columns]
    return [list(value) if isinstance(value, tuple) else value for value in values]


def _from_array(value: object) -> object:
    return tuple(value) if isinstance(value, list) else value


def _insert(table: str, columns: Sequence[str]) -> sql.Composed:
    return sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
        sql.Identifier(table), _names(columns), sql.SQL(", ").join([sql.Placeholder()] * len(columns))
    )


def _names(columns: Sequence[str], *table: str) -> sql.Composed:
    return sql.SQL(", ").join(sql.Identifier(*table, name) for name in columns)
