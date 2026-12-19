"""PostgreSQL에 넣기. psycopg 3과 손으로 쓴 SQL만 쓴다(결정 6).

연결은 autocommit으로 열고, 한 단위를 바꿔 넣는 일만 `with conn.transaction()` 하나로 묶는다
(psycopg 3.3 문서 'Transactions management'가 권하는 방식). 그래서 단위 하나를 넣다가 오류가
나면 그 단위는 넣기 전 상태로 돌아가고, 이미 끝난 다른 단위는 그대로 남는다.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from importlib.resources import files

import psycopg
from psycopg import sql

from .cache import CachedUnit
from .config import DbSettings
from .errors import LoaderBusyError
from .parse import TRADE_COLUMNS, Trade
from .regions import Region

# 적재가 한 번에 하나만 돌게 하는 advisory lock 번호. 이 과제 안에서만 쓰는 임의의 수다.
LOADER_LOCK_ID = 2026121901

_INSERT_TRADE = sql.SQL("INSERT INTO apt_trade (load_id, {columns}) VALUES ({placeholders})").format(
    columns=sql.SQL(", ").join(sql.Identifier(name) for name in TRADE_COLUMNS),
    placeholders=sql.SQL(", ").join([sql.Placeholder()] * (len(TRADE_COLUMNS) + 1)),
)


def connect(settings: DbSettings) -> psycopg.Connection:
    return psycopg.connect(**settings.connect_kwargs(), autocommit=True)


def schema_sql() -> str:
    return files("real_estate_qa_agent").joinpath("schema.sql").read_text(encoding="utf-8")


def ensure_schema(conn: psycopg.Connection, regions: Sequence[Region]) -> None:
    """스키마를 만들고 지역 표를 채운다. 몇 번을 불러도 된다."""
    with conn.transaction():
        conn.execute(schema_sql())
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO region (lawd_cd, sido_nm, sgg_nm) VALUES (%s, %s, %s) "
                "ON CONFLICT (lawd_cd) DO UPDATE SET sido_nm = EXCLUDED.sido_nm, sgg_nm = EXCLUDED.sgg_nm",
                [(r.lawd_cd, r.sido_nm, r.sgg_nm) for r in regions],
            )


@contextmanager
def loader_lock(conn: psycopg.Connection) -> Iterator[None]:
    """같은 DB에서 적재가 둘 이상 돌지 않게 한다.

    두 적재가 같은 단위를 동시에 바꾸면, READ COMMITTED에서 서로 상대가 넣는 중인 행을 보지 못해
    둘 다 넣은 행이 남을 수 있다. 그래서 적재 전체를 세션 advisory lock 하나로 묶는다.
    """
    acquired = conn.execute("SELECT pg_try_advisory_lock(%s)", (LOADER_LOCK_ID,)).fetchone()[0]
    if not acquired:
        raise LoaderBusyError("다른 적재가 이 DB에서 돌고 있습니다. 그쪽이 끝난 뒤 다시 실행하세요.")
    try:
        yield
    finally:
        conn.execute("SELECT pg_advisory_unlock(%s)", (LOADER_LOCK_ID,))


def replace_unit(conn: psycopg.Connection, unit: CachedUnit, trades: Sequence[Trade]) -> int:
    """(지역코드, 계약월) 단위의 행을 모두 지우고 trades로 바꾼다. 새 적재 기록 번호를 돌려준다."""
    meta = unit.meta
    for trade in trades:
        if (trade.lawd_cd, trade.deal_ym) != (meta.lawd_cd, meta.deal_ym):
            raise ValueError(f"다른 단위의 거래가 섞였습니다: {trade.lawd_cd}/{trade.deal_ym}")
    with conn.transaction():
        conn.execute(
            "DELETE FROM apt_trade WHERE lawd_cd = %s AND deal_ym = %s",
            (meta.lawd_cd, meta.deal_ym),
        )
        load_id = conn.execute(
            "INSERT INTO load_log (lawd_cd, deal_ym, fetched_at, total_count, row_count, page_count, source_sha256) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING load_id",
            (
                meta.lawd_cd,
                meta.deal_ym,
                meta.fetched_at,
                meta.total_count,
                len(trades),
                len(unit.pages),
                unit.sha256(),
            ),
        ).fetchone()[0]
        if trades:
            with conn.cursor() as cur:
                cur.executemany(_INSERT_TRADE, [(load_id, *trade.as_row()) for trade in trades])
    return load_id
