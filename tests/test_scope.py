"""범위 값 시험: 답 끝의 안내가 말하는 범위, 받은 날과 DB에 든 것을 견주는 scope_mismatches와 fetched_on_mismatch.

프롬프트 글에 같은 값이 적혀 있는지는 test_prompt.py가 본다.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime

import psycopg
import pytest
from conftest import AgentDb
from fakes import FETCHED_AT, items_for, unit_with

from real_estate_qa_agent import db, scope
from real_estate_qa_agent.cache import UnitKey
from real_estate_qa_agent.regions import SEOUL_GU


def test_scope_values() -> None:
    """v0.1이 받은 범위다. 적재 범위의 기본값이나 구 목록을 바꾸면 프롬프트와 안내도 함께 바뀌므로 여기서 걸리게 한다."""
    assert (scope.REGION_LABEL, scope.FIRST_MONTH, scope.LAST_MONTH) == ("서울 25개 구", "2020-01", "2026-10")
    assert date.fromisoformat(scope.FETCHED_ON) == date(2026, 12, 19)


@pytest.fixture
def conn(db_conn: psycopg.Connection) -> psycopg.Connection:
    db.ensure_schema(db_conn, SEOUL_GU)
    return db_conn


def load_one(conn: psycopg.Connection, lawd_cd: str, deal_ym: str, fetched_at: datetime = FETCHED_AT) -> None:
    key = UnitKey(lawd_cd, deal_ym)
    unit, trades = unit_with(key, items_for(key, 1))
    db.replace_unit(conn, replace(unit, meta=replace(unit.meta, fetched_at=fetched_at)), trades)


def test_empty_database_is_reported(conn: psycopg.Connection) -> None:
    assert scope.scope_mismatches(conn) == ["DB에 거래가 한 건도 없습니다. 먼저 ingest load를 돌리세요."]


def test_database_with_one_district_and_one_month_is_reported(conn: psycopg.Connection) -> None:
    load_one(conn, "11110", "202407")
    months, districts = scope.scope_mismatches(conn)
    assert "DB의 계약월은 2024-07 ~ 2024-07인데 안내 문구는 2020-01 ~ 2026-10" in months
    assert "DB에 거래가 있는 구는 1개인데 안내 문구는 서울 25개 구" in districts


def test_database_that_covers_the_stated_scope_has_nothing_to_report(conn: psycopg.Connection) -> None:
    first, last = scope.FIRST_MONTH.replace("-", ""), scope.LAST_MONTH.replace("-", "")
    for region in SEOUL_GU:
        load_one(conn, region.lawd_cd, first)
    assert len(scope.scope_mismatches(conn)) == 1  # 구는 다 있고 끝 달만 다르다
    load_one(conn, SEOUL_GU[0].lawd_cd, last)
    assert scope.scope_mismatches(conn) == []


def test_read_only_account_can_run_the_check(agent_db: AgentDb) -> None:
    load_one(agent_db.owner, "11110", "202407")
    assert len(scope.scope_mismatches(agent_db.agent)) == 2


# ---- 받은 날


def test_data_fetched_on_the_stated_day_has_nothing_to_report(conn: psycopg.Connection) -> None:
    assert scope.fetched_on_mismatch(conn) is None  # 아직 넣은 것이 없다
    load_one(conn, "11110", "202407")
    # 날짜는 한국 시간으로 본다. 2026-12-18 15:00 UTC가 한국의 12-19 0시이고 2026-12-19 15:00 UTC가 12-20 0시다.
    load_one(conn, "11110", "202408", datetime(2026, 12, 18, 15, 0, tzinfo=UTC))
    load_one(conn, "11110", "202409", datetime(2026, 12, 19, 14, 59, 59, tzinfo=UTC))
    assert scope.fetched_on_mismatch(conn) is None


@pytest.mark.parametrize(
    ("fetched_at", "days"),
    [
        (datetime(2026, 12, 18, 14, 59, 59, tzinfo=UTC), "2026-12-18 ~ 2026-12-19"),
        (datetime(2026, 12, 19, 15, 0, tzinfo=UTC), "2026-12-19 ~ 2026-12-20"),
    ],
)
def test_unit_fetched_on_another_day_is_reported(conn: psycopg.Connection, fetched_at: datetime, days: str) -> None:
    load_one(conn, "11110", "202407")
    load_one(conn, "11110", "202408", fetched_at)
    report = scope.fetched_on_mismatch(conn)
    assert report is not None
    assert f"받은 날은 {days}인데 답 끝의 안내와 시스템 프롬프트는 2026-12-19라고 적습니다" in report


def test_only_the_last_load_of_a_unit_counts(conn: psycopg.Connection) -> None:
    """적재 기록은 쌓인다. 앞서 넣은 것은 행이 지워졌으므로 그때의 받은 날은 보지 않는다."""
    later = datetime(2027, 1, 5, 3, 0, tzinfo=UTC)
    load_one(conn, "11110", "202407", later)
    load_one(conn, "11110", "202407")
    assert scope.fetched_on_mismatch(conn) is None
    load_one(conn, "11110", "202407", later)
    assert "받은 날은 2027-01-05인데" in (scope.fetched_on_mismatch(conn) or "")
