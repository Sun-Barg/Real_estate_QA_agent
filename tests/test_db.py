"""넣기(DB) 시험: 스키마, 단위째 바꿔 넣기, 실패하면 그대로, 해제 건 뷰, 동시 적재 막기, 글자 정렬 규칙.

임시 스키마 안에서만 돈다(conftest.py의 db_conn). 정렬 규칙이 다른 DB를 알아보는 시험 하나만 임시 데이터베이스
(reqa_test_locale_...)를 만들었다가 지운다.
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from pathlib import Path

import psycopg
import pytest
from fakes import FETCHED_AT, items_for, make_page, unit_with
from psycopg import sql

from real_estate_qa_agent import db
from real_estate_qa_agent.cache import UnitKey
from real_estate_qa_agent.config import load_settings
from real_estate_qa_agent.errors import DbLocaleError, LoaderBusyError, SchemaMismatchError
from real_estate_qa_agent.parse import TRADE_COLUMNS
from real_estate_qa_agent.regions import SEOUL_GU

SQL_EXAMPLES = Path(__file__).resolve().parents[1] / "sql" / "examples"


def count(conn: psycopg.Connection, query: str, params: tuple = ()) -> int:
    return conn.execute(query, params).fetchone()[0]


@pytest.fixture
def conn(db_conn: psycopg.Connection) -> psycopg.Connection:
    db.ensure_schema(db_conn, SEOUL_GU)
    return db_conn


A = UnitKey("11110", "202407")
B = UnitKey("11110", "202408")
C = UnitKey("11680", "202407")


def test_schema_can_be_applied_again(conn: psycopg.Connection) -> None:
    db.ensure_schema(conn, SEOUL_GU)
    assert count(conn, "SELECT count(*) FROM region") == 25


def test_trade_columns_match_table(conn: psycopg.Connection) -> None:
    columns = [
        row[0]
        for row in conn.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = current_schema() AND table_name = 'apt_trade' ORDER BY ordinal_position"
        )
    ]
    assert columns == ["trade_id", "load_id", *TRADE_COLUMNS]


def test_values_round_trip(conn: psycopg.Connection) -> None:
    unit, trades = unit_with(A, items_for(A, 1, dealAmount="135,500", excluUseAr="84.9876", floor="-1"))
    db.replace_unit(conn, unit, trades)
    row = conn.execute(
        "SELECT deal_amount_manwon, exclu_use_ar::text, floor, deal_date, bonbun FROM apt_trade"
    ).fetchone()
    assert row == (135500, "84.9876", -1, date(2024, 7, 15), "0001")


def test_dates_are_stored_as_date(conn: psycopg.Connection) -> None:
    items = items_for(A, 2)
    items[0]["rgstDate"] = "24.09.30"
    items[1]["cdealType"] = "O"
    items[1]["cdealDay"] = "24.08.01"
    db.replace_unit(conn, *unit_with(A, items))
    rows = conn.execute(
        "SELECT rgst_date, cdeal_day, pg_typeof(rgst_date)::text, pg_typeof(cdeal_day)::text "
        "FROM apt_trade ORDER BY apt_seq"
    ).fetchall()
    assert rows == [(date(2024, 9, 30), None, "date", "date"), (None, date(2024, 8, 1), "date", "date")]


def test_old_trade_table_is_refused_before_schema(conn: psycopg.Connection) -> None:
    # 날짜 열을 바꾸기 전(2026-12-19 첫 커밋)의 표를 흉내 낸다
    conn.execute("ALTER TABLE apt_trade RENAME COLUMN rgst_date TO rgst_date_raw")
    with pytest.raises(SchemaMismatchError) as caught:
        db.ensure_schema(conn, SEOUL_GU)
    message = str(caught.value)
    assert "없는 열: rgst_date" in message
    assert "코드에 없는 열: rgst_date_raw" in message
    assert "docker compose down -v" in message


def test_same_unit_twice_leaves_one_copy(conn: psycopg.Connection) -> None:
    unit, trades = unit_with(A, items_for(A, 3))
    first = db.replace_unit(conn, unit, trades)
    second = db.replace_unit(conn, unit, trades)
    assert count(conn, "SELECT count(*) FROM apt_trade") == 3
    assert count(conn, "SELECT count(DISTINCT load_id) FROM apt_trade") == 1
    assert count(conn, "SELECT max(load_id) FROM apt_trade") == second > first
    assert count(conn, "SELECT count(*) FROM load_log") == 2  # 적재 기록은 쌓인다


def test_load_log_says_which_original_was_loaded(conn: psycopg.Connection) -> None:
    """적재 기록은 행이 어느 원본에서 왔는지의 근거다. 해시는 쪽마다 길이(8바이트)와 본문을 이어 여기서 따로 구한다."""
    unit, trades = unit_with(A, items_for(A, 3))
    unit = replace(unit, pages=(*unit.pages, make_page([], total_count=3, page_no=2)))
    load_id = db.replace_unit(conn, unit, trades)
    original = b"".join(len(body).to_bytes(8, "big") + body for body in unit.pages)
    assert conn.execute(
        "SELECT load_id, lawd_cd, deal_ym, fetched_at, total_count, row_count, page_count, source_sha256 FROM load_log"
    ).fetchall() == [(load_id, "11110", "202407", FETCHED_AT, 3, 3, 2, hashlib.sha256(original).hexdigest())]


def test_reloading_one_unit_leaves_others_alone(conn: psycopg.Connection) -> None:
    for key, n in ((A, 3), (B, 2), (C, 4)):
        db.replace_unit(conn, *unit_with(key, items_for(key, n)))
    db.replace_unit(conn, *unit_with(A, items_for(A, 1)))  # A가 3건에서 1건으로 바뀌었다

    per_unit = {
        (lawd, ym): n for lawd, ym, n in conn.execute("SELECT lawd_cd, deal_ym, count(*) FROM apt_trade GROUP BY 1, 2")
    }
    assert per_unit == {("11110", "202407"): 1, ("11110", "202408"): 2, ("11680", "202407"): 4}


def test_failed_load_keeps_previous_rows(conn: psycopg.Connection) -> None:
    unit, trades = unit_with(A, items_for(A, 3))
    db.replace_unit(conn, unit, trades)
    logs_before = count(conn, "SELECT count(*) FROM load_log")

    bad = list(trades)
    bad[-1] = replace(bad[-1], deal_amount_manwon=0)  # CHECK에 걸리는 행
    with pytest.raises(psycopg.errors.CheckViolation):
        db.replace_unit(conn, unit, bad)

    assert count(conn, "SELECT count(*) FROM apt_trade") == 3  # 지우기도 되돌려졌다
    assert count(conn, "SELECT count(*) FROM load_log") == logs_before


def test_empty_unit_clears_rows_and_records_load(conn: psycopg.Connection) -> None:
    db.replace_unit(conn, *unit_with(A, items_for(A, 2)))
    db.replace_unit(conn, *unit_with(A, []))
    assert count(conn, "SELECT count(*) FROM apt_trade") == 0
    assert count(conn, "SELECT row_count FROM load_log ORDER BY load_id DESC LIMIT 1") == 0


def test_view_leaves_out_cancelled_trades(conn: psycopg.Connection) -> None:
    items = items_for(A, 3)
    items[1]["cdealType"] = "O"
    db.replace_unit(conn, *unit_with(A, items))
    assert count(conn, "SELECT count(*) FROM apt_trade") == 3  # 해제 건도 행으로 남는다
    assert count(conn, "SELECT count(*) FROM apt_trade_not_cancelled") == 2


def test_table_refuses_unknown_cancel_value(conn: psycopg.Connection) -> None:
    unit, trades = unit_with(A, items_for(A, 1))
    odd = [replace(trades[0], cdeal_type="Y")]
    with pytest.raises(psycopg.errors.CheckViolation):
        db.replace_unit(conn, unit, odd)


def test_mixed_units_are_refused(conn: psycopg.Connection) -> None:
    unit, _ = unit_with(A, items_for(A, 1))
    _, other = unit_with(B, items_for(B, 1))
    with pytest.raises(ValueError, match="섞였습니다"):
        db.replace_unit(conn, unit, other)


def test_second_loader_is_refused(conn: psycopg.Connection) -> None:
    other = psycopg.connect(**load_settings().db.connect_kwargs(), autocommit=True)
    try:
        with db.loader_lock(other), pytest.raises(LoaderBusyError), db.loader_lock(conn):
            pass
        with db.loader_lock(conn):  # 앞의 적재가 끝나면 잡을 수 있다
            pass
    finally:
        other.close()


@pytest.mark.parametrize("path", sorted(SQL_EXAMPLES.glob("*.sql")), ids=lambda p: p.name)
def test_example_sql_runs(conn: psycopg.Connection, path: Path) -> None:
    items = items_for(A, 2)
    items[0]["cdealType"] = "O"
    items[0]["cdealDay"] = "24.08.01"
    items[1]["rgstDate"] = "24.09.30"
    db.replace_unit(conn, *unit_with(A, items))
    db.replace_unit(conn, *unit_with(C, items_for(C, 1)))
    rows = conn.execute(path.read_text(encoding="utf-8")).fetchall()
    if path.name.startswith("02_"):
        assert rows == []  # 점검 쿼리: 맞으면 0행
    else:
        assert rows


# ---- 글자 정렬 규칙(2026-12-22에 내장 C.UTF-8로 정함)

KOREAN_WORDS = ["중구", "강남구", "탑", "가람"]


def sorted_by_db(conn: psycopg.Connection, words: list[str]) -> list[str]:
    return conn.execute("SELECT array_agg(w ORDER BY w) FROM unnest(%s::text[]) AS w", (words,)).fetchone()[0]


def test_database_uses_the_builtin_c_utf8_locale(db_conn: psycopg.Connection) -> None:
    assert db.db_locale(db_conn) == db.EXPECTED_DB_LOCALE == ("b", "C.UTF-8")
    db.check_db_locale(db_conn)


def test_korean_sorts_in_dictionary_order(db_conn: psycopg.Connection) -> None:
    assert sorted_by_db(db_conn, KOREAN_WORDS) == ["가람", "강남구", "중구", "탑"]


@pytest.fixture
def image_default_db(db_conn: psycopg.Connection) -> Iterator[psycopg.Connection]:
    """이미지 기본값이던 정렬 규칙(libc en_US.utf8)으로 만든 임시 데이터베이스. 끝나면 지운다.

    적재 계정이 데이터베이스를 만들 수 있어야 한다(Compose가 만든 계정은 superuser다).
    """
    name = f"reqa_test_locale_{uuid.uuid4().hex[:10]}"
    quoted = sql.Identifier(name)
    db_conn.execute(
        sql.SQL("CREATE DATABASE {} TEMPLATE template0 LOCALE_PROVIDER libc LOCALE 'en_US.utf8'").format(quoted)
    )
    try:
        kwargs = {**load_settings().db.connect_kwargs(), "dbname": name}
        with psycopg.connect(**kwargs, autocommit=True) as conn:
            yield conn
    finally:
        db_conn.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(quoted))


def test_database_made_with_the_image_default_is_refused(image_default_db: psycopg.Connection) -> None:
    conn = image_default_db
    assert db.db_locale(conn) == ("c", "en_US.utf8")
    with pytest.raises(DbLocaleError) as caught:
        db.ensure_schema(conn, SEOUL_GU)
    message = str(caught.value)
    assert "libc en_US.utf8" in message and "docker compose down -v" in message
    assert db.table_columns(conn, "apt_trade") == []  # 표를 만들기 전에 멈췄다

    # 규칙을 바꾼 이유: 이 규칙은 한글을 글자 수가 적은 것부터 놓는다(이 이미지의 glibc에서 본 것).
    ordered = sorted_by_db(conn, KOREAN_WORDS)
    assert ordered.index("중구") < ordered.index("강남구")
    assert ordered.index("탑") < ordered.index("가람")
