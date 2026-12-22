"""범위 값 시험: 답 끝의 안내가 말하는 범위와 DB에 든 것을 견주는 scope_mismatches.

프롬프트 글에 같은 값이 적혀 있는지는 test_prompt.py가 본다.
"""

from __future__ import annotations

from datetime import date

import psycopg
import pytest
from conftest import AgentDb
from fakes import items_for, unit_with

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


def load_one(conn: psycopg.Connection, lawd_cd: str, deal_ym: str) -> None:
    key = UnitKey(lawd_cd, deal_ym)
    db.replace_unit(conn, *unit_with(key, items_for(key, 1)))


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
