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
from .errors import DbLocaleError, LoaderBusyError, SchemaMismatchError
from .parse import TRADE_COLUMNS, Trade
from .regions import Region

# 적재가 한 번에 하나만 돌게 하는 advisory lock 번호. 이 과제 안에서만 쓰는 임의의 수다.
LOADER_LOCK_ID = 2026121901

# apt_trade 표의 열과 순서. schema.sql과 parse.Trade가 함께 정한다.
TRADE_TABLE_COLUMNS: tuple[str, ...] = ("trade_id", "load_id", *TRADE_COLUMNS)

_INSERT_TRADE = sql.SQL("INSERT INTO apt_trade (load_id, {columns}) VALUES ({placeholders})").format(
    columns=sql.SQL(", ").join(sql.Identifier(name) for name in TRADE_COLUMNS),
    placeholders=sql.SQL(", ").join([sql.Placeholder()] * (len(TRADE_COLUMNS) + 1)),
)


# DB의 기본 정렬 규칙으로 정한 것: (제공자, 로캘). 'b'는 PostgreSQL에 내장된 제공자다(17부터 있다).
# docker-compose.yml의 POSTGRES_INITDB_ARGS가 DB를 처음 만들 때 이렇게 정한다.
EXPECTED_DB_LOCALE = ("b", "C.UTF-8")
_LOCALE_PROVIDERS = {"b": "builtin", "c": "libc", "i": "icu"}


def connect(settings: DbSettings) -> psycopg.Connection:
    return psycopg.connect(**settings.connect_kwargs(), autocommit=True)


def db_locale(conn: psycopg.Connection) -> tuple[str, str]:
    """이 DB의 기본 정렬 규칙을 (제공자, 로캘)로 돌려준다. libc 제공자는 로캘이 datcollate에 있다."""
    provider, locale, collate = conn.execute(
        "SELECT datlocprovider, datlocale, datcollate FROM pg_database WHERE datname = current_database()"
    ).fetchone()
    return provider, locale if locale is not None else collate


def check_db_locale(conn: psycopg.Connection) -> None:
    """DB의 기본 정렬 규칙이 내장 C.UTF-8이 아니면 멈추고 할 일을 알린다.

    이미지 기본값(libc en_US.utf8, glibc 2.41)으로 만든 DB는 한글을 글자 수가 적은 것부터 정렬한다
    ('중구'가 '강남구'보다 앞이고, '탑' < '가람'이 참이다). 이름순 정렬과 글자 비교의 결과가 달라지고,
    단지명 37만 행을 정렬하는 쿼리가 8초를 넘었다(내장 C.UTF-8로 만든 DB에서는 0.12초, 2026-12-22,
    v0.1 데이터, 클라우드 컨테이너). 정렬 규칙은 DB를 만들 때 정해지므로 고치려면 DB를 다시 만든다.
    """
    found = db_locale(conn)
    if found == EXPECTED_DB_LOCALE:
        return
    provider, locale = found
    raise DbLocaleError(
        f"DB의 글자 정렬 규칙이 {_LOCALE_PROVIDERS.get(provider, provider)} {locale}입니다. "
        "이 과제는 PostgreSQL에 내장된 C.UTF-8로 만든 DB를 씁니다(이미지 기본값은 한글을 글자 수가 적은 것부터 "
        "정렬합니다). docker-compose.yml이 DB를 그렇게 만들도록 바뀌었으니, docker compose down -v로 DB를 지우고 "
        "docker compose up -d --wait로 다시 띄운 뒤 load를 돌리세요. 행은 data/raw/의 저장본에서 다시 만들어지고 "
        "API에 다시 요청하지 않습니다."
    )


def schema_sql() -> str:
    return files("real_estate_qa_agent").joinpath("schema.sql").read_text(encoding="utf-8")


def table_columns(conn: psycopg.Connection, table: str) -> list[str]:
    """지금 스키마(search_path의 첫 스키마)에 있는 표의 열 이름. 표가 없으면 빈 목록."""
    rows = conn.execute(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_schema = current_schema() AND table_name = %s ORDER BY ordinal_position",
        (table,),
    ).fetchall()
    return [row[0] for row in rows]


def check_trade_table(conn: psycopg.Connection) -> None:
    """apt_trade 표가 이미 있는데 열이 지금 코드와 다르면 멈춘다. 표가 없으면 그냥 지나간다.

    schema.sql은 있는 표를 고치지 않으므로(CREATE TABLE IF NOT EXISTS), 열이 바뀐 뒤 옛 DB에 넣으면
    알아보기 어려운 SQL 오류가 난다. 그 전에 무엇이 다른지와 할 일을 알린다.
    """
    existing = table_columns(conn, "apt_trade")
    if not existing or existing == list(TRADE_TABLE_COLUMNS):
        return
    missing = [name for name in TRADE_TABLE_COLUMNS if name not in existing]
    extra = [name for name in existing if name not in TRADE_TABLE_COLUMNS]
    if missing or extra:
        detail = f"없는 열: {', '.join(missing) or '없음'}, 코드에 없는 열: {', '.join(extra) or '없음'}"
    else:
        detail = "열 순서가 다릅니다"
    raise SchemaMismatchError(
        f"DB의 apt_trade 표가 지금 코드와 다릅니다({detail}). 스키마가 바뀐 뒤 옛 DB를 쓰고 있습니다. "
        "DB의 행은 모두 data/raw/의 저장본에서 다시 만들 수 있으니, docker compose down -v로 DB를 지우고 "
        "docker compose up -d --wait로 다시 띄운 뒤 load를 돌리세요. API에 다시 요청하지 않습니다."
    )


def ensure_schema(conn: psycopg.Connection, regions: Sequence[Region]) -> None:
    """스키마를 만들고 지역 표를 채운다. 몇 번을 불러도 된다.

    정렬 규칙이 다른 DB면 DbLocaleError, 열이 다른 옛 표가 있으면 SchemaMismatchError로 멈춘다.
    """
    with conn.transaction():
        check_db_locale(conn)
        check_trade_table(conn)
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
