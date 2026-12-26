"""run_sql 도구 시험: 읽기 전용, 언제나 ROLLBACK, 시간 제한, 행 수와 글자 수의 상한, 오류를 글로 돌려주기.

DB가 실제로 거절하는지를 보는 시험이라 임시 스키마와 임시 읽기 전용 계정으로 돈다(conftest.py의 agent_db).
표의 값은 fakes.py의 가짜 거래다.
"""

from __future__ import annotations

import json
import math
import uuid
from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace

import psycopg
import pytest
from conftest import AgentDb
from fakes import items_for, unit_with

from real_estate_qa_agent import db, sqltool
from real_estate_qa_agent.cache import UnitKey
from real_estate_qa_agent.sqltool import TOOL_NAME, SqlLimits, SqlResult, SqlTool, _error_text, _to_cell, tool_spec

UNIT = UnitKey("11110", "202407")
CLIPPED = "…(잘림)"


@pytest.fixture
def loaded(agent_db: AgentDb) -> AgentDb:
    """가짜 거래 5건(1건은 해제)이 든 임시 스키마."""
    items = items_for(UNIT, 5)
    items[0].update(cdealType="O", cdealDay="24.08.01")
    db.replace_unit(agent_db.owner, *unit_with(UNIT, items))
    return agent_db


@pytest.fixture
def tool(loaded: AgentDb) -> SqlTool:
    return SqlTool(loaded.agent)


def test_select_returns_columns_and_rows(tool: SqlTool) -> None:
    result = tool.run(
        "SELECT apt_nm, deal_amount_manwon, exclu_use_ar, deal_date, cdeal_type, floor > 0 AS above_ground "
        "FROM apt_trade ORDER BY trade_id LIMIT 2"
    )
    assert result.ok and not result.truncated
    assert result.columns == ("apt_nm", "deal_amount_manwon", "exclu_use_ar", "deal_date", "cdeal_type", "above_ground")
    # 정수는 정수로, numeric은 실수로, 날짜는 글자로, 빈 값은 None으로, 참거짓은 그대로 온다.
    assert result.rows[0] == ("가상단지", 12000, 59.99, "2024-07-15", "O", True)
    assert result.rows[1] == ("가상단지", 12000, 59.99, "2024-07-15", None, True)


def test_view_leaves_out_cancelled(tool: SqlTool) -> None:
    assert tool.run("SELECT count(*) FROM apt_trade").rows == ((5,),)
    assert tool.run("SELECT count(*) FROM apt_trade_not_cancelled").rows == ((4,),)


def test_percent_sign_in_query_is_not_a_placeholder(tool: SqlTool) -> None:
    assert tool.run("SELECT count(*) FROM apt_trade WHERE apt_nm LIKE '%단지%'").rows == ((5,),)


def test_rows_beyond_the_limit_are_cut_and_reported(loaded: AgentDb) -> None:
    tool = SqlTool(loaded.agent, SqlLimits(max_rows=3))
    result = tool.run("SELECT trade_id FROM apt_trade ORDER BY trade_id")
    assert result.truncated and len(result.rows) == 3
    payload = json.loads(result.to_model_text())
    assert payload["truncated"] is True and payload["row_count"] == 3
    assert "3행" in payload["notes"][0]

    exact = tool.run("SELECT trade_id FROM apt_trade ORDER BY trade_id LIMIT 3")
    assert not exact.truncated and exact.notes == ()  # 딱 상한만큼이면 잘린 것이 아니다


def test_long_cells_are_clipped(loaded: AgentDb) -> None:
    tool = SqlTool(loaded.agent, SqlLimits(max_cell_chars=10))
    result = tool.run("SELECT repeat('가', 5000) AS long_text, 'short' AS short_text")
    assert result.rows[0] == ("가" * 10 + "…(잘림)", "short")
    assert result.clipped_cells == 1 and "10자" in result.notes[0]


def test_oversized_result_is_refused_as_a_whole(loaded: AgentDb) -> None:
    tool = SqlTool(loaded.agent, SqlLimits(max_result_chars=200))
    result = tool.run("SELECT repeat('x', 150) AS a, repeat('y', 150) AS b")
    assert not result.ok and result.rows == ()
    assert "상한 200자" in result.error


def test_huge_numbers_are_clipped_like_long_text(tool: SqlTool) -> None:
    result = tool.run("SELECT factorial(2000) AS whole, 1e400::numeric + 0.5 AS real")
    digits = format(Decimal(math.factorial(2000)), "f")
    assert result.rows == ((digits[:200] + CLIPPED, "1" + "0" * 199 + CLIPPED),)
    assert result.clipped_cells == 2 and "200자" in result.notes[0]
    assert json.loads(result.to_model_text())["rows"] == [list(result.rows[0])]


def test_long_error_text_is_clipped(tool: SqlTool) -> None:
    """PostgreSQL은 틀린 값을 오류 글에 그대로 싣는다. 자르지 않으면 이 쿼리의 오류 글은 30만 자가 넘는다."""
    result = tool.run("SELECT repeat('x', 300000)::int")
    assert result.sqlstate == "22P02"
    assert result.error.startswith('invalid input syntax for type integer: "xxx')
    assert result.error.endswith(CLIPPED) and len(result.error) == 500 + len(CLIPPED)

    detail_is_long = tool.run("""SELECT ('{"a": ' || repeat('x', 300000) || '}')::json""")
    primary, detail = detail_is_long.error.split(" DETAIL: ")
    assert primary == "invalid input syntax for type json"
    assert detail.startswith('Token "xxx') and len(detail) == 500 + len(CLIPPED)


def test_each_piece_of_an_error_is_clipped_by_itself() -> None:
    """긴 설명 하나가 뒤에 오는 DETAIL과 HINT를 밀어내지 않는다."""

    class Raised(psycopg.Error):
        diag = SimpleNamespace(message_primary="가" * 11, message_detail="나" * 10, message_hint="다" * 11)

    assert _error_text(Raised(), 10) == f"{'가' * 10}{CLIPPED} DETAIL: {'나' * 10} HINT: {'다' * 10}{CLIPPED}"


def test_ordinary_error_keeps_its_whole_hint(tool: SqlTool) -> None:
    median = "percentile_cont(0.5) WITHIN GROUP (ORDER BY deal_amount_manwon)"
    result = tool.run(f"SELECT round({median}, 1) FROM apt_trade")
    assert result.sqlstate == "42883"
    assert " HINT: " in result.error and result.error.endswith("You might need to add explicit type casts.")


@pytest.mark.parametrize(
    ("query", "name"),
    [
        ("SELECT '\ud800'", "UnicodeEncodeError"),  # 쿼리의 글자를 DB로 보낼 수 없다
        ("""SELECT '"\\ud800"'::json""", "UnicodeEncodeError"),  # 결과의 글자를 다음 요청에 실을 수 없다
        ("SELECT repeat('1', 5000)::json", "ValueError"),  # 4,300자리를 넘는 정수
        ("SELECT (repeat('[', 12000) || repeat(']', 12000))::json", "RecursionError"),  # 깊게 겹친 배열
    ],
)
def test_values_python_cannot_carry_come_back_as_errors(tool: SqlTool, loaded: AgentDb, query: str, name: str) -> None:
    """모델이 쓴 SQL에서 나온 것이므로 DB 오류처럼 돌려준다. 예외로 올리면 실행과 채점이 통째로 멈춘다."""
    result = tool.run(query)
    assert result.rows == () and result.sqlstate is None and f"({name})" in result.error
    result.to_model_text().encode("utf-8")
    assert loaded.agent.info.transaction_status == psycopg.pq.TransactionStatus.IDLE
    assert tool.run("SELECT 1 AS one").rows == ((1,),)


def test_bug_in_the_tool_is_not_reported_as_a_query_error(
    tool: SqlTool, loaded: AgentDb, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(value: object, max_chars: int) -> object:
        raise TypeError("코드의 버그")

    monkeypatch.setattr(sqltool, "_to_cell", broken)
    with pytest.raises(TypeError, match="코드의 버그"):
        tool.run("SELECT 1")
    assert loaded.agent.info.transaction_status == psycopg.pq.TransactionStatus.IDLE


# ---- interval 값(v0.3)


def test_months_in_an_interval_are_not_counted_as_thirty_days(tool: SqlTool) -> None:
    """8월 1일부터 10월 16일까지는 76일이다. 고치기 전에는 age()의 값이 "75 days, 0:00:00"으로 갔다.

    psycopg의 기본 로더가 interval의 한 달을 30일로 쳐서 timedelta로 바꾸기 때문이다. 날짜끼리 뺀 값은 정수라서
    그때도 76이었다.
    """
    result = tool.run(
        "SELECT age(DATE '2024-10-16', DATE '2024-08-01') AS gap, DATE '2024-10-16' - DATE '2024-08-01' AS days"
    )
    assert result.rows == (("2 mons 15 days", 76),)
    assert json.loads(result.to_model_text())["rows"] == [["2 mons 15 days", 76]]


def test_interval_from_a_column_of_the_table(tool: SqlTool) -> None:
    """가짜 거래의 계약일은 모두 2024-07-15다. 10월 16일까지는 93일이고, 한 달을 30일로 치면 91일이 된다."""
    result = tool.run(
        "SELECT age(DATE '2024-10-16', min(deal_date)) AS gap, DATE '2024-10-16' - min(deal_date) AS days FROM apt_trade"
    )
    assert result.rows == (("3 mons 1 day", 93),)


@pytest.mark.parametrize(
    ("expression", "text"),
    [
        ("age(TIMESTAMP '2025-03-31', TIMESTAMP '2024-01-15')", "1 year 2 mons 16 days"),
        ("TIMESTAMP '2024-10-16 03:00' - TIMESTAMP '2024-08-01'", "76 days 03:00:00"),
        ("make_interval(months => 1)", "1 mon"),  # 고치기 전에는 30 days와 가릴 수 없었다
        ("make_interval(years => 1)", "1 year"),
        ("INTERVAL '30 days'", "30 days"),
        ("INTERVAL '-1 day +02:03:00'", "-1 days +02:03:00"),
        ("INTERVAL '1.5 seconds'", "00:00:01.5"),
        ("INTERVAL '0'", "00:00:00"),
        ("INTERVAL '1000000 years'", "1000000 years"),
        ("'infinity'::interval", "infinity"),  # 고치기 전에는 "0:00:00"으로 갔다
    ],
)
def test_interval_comes_back_as_postgresql_writes_it(tool: SqlTool, expression: str, text: str) -> None:
    assert tool.run(f"SELECT {expression} AS gap").rows == ((text,),)


def test_empty_interval_and_intervals_inside_other_values(tool: SqlTool) -> None:
    """빈 값은 빈 값으로, 배열 안의 interval도 같은 글자로 온다. json 안의 것은 PostgreSQL이 이미 글자로 적는다."""
    result = tool.run(
        "SELECT NULL::interval AS none, ARRAY[INTERVAL '2 mons 15 days', INTERVAL '1 day'] AS list, "
        "to_json(INTERVAL '2 mons 15 days') AS json"
    )
    assert result.rows == ((None, '["2 mons 15 days", "1 day"]', "2 mons 15 days"),)


def test_interval_text_does_not_follow_the_style_set_outside_the_tool(tool: SqlTool, loaded: AgentDb) -> None:
    """DB나 계정에 다른 IntervalStyle이 걸려 있어도 모델이 보는 글자는 같다. 도구는 그 설정을 바꿔 놓지 않는다.

    고치기 전에는 이 연결에서 psycopg의 기본 로더가 NotImplementedError를 냈고, 도구는 그것을 버그로 보고 올렸다.
    """
    loaded.agent.execute("SET intervalstyle = 'iso_8601'")
    assert tool.run("SELECT INTERVAL '2 mons 15 days' AS gap").rows == (("2 mons 15 days",),)
    assert loaded.agent.execute("SHOW intervalstyle").fetchone() == ("iso_8601",)


def test_interval_style_chosen_inside_the_query_is_kept_for_that_call_only(tool: SqlTool) -> None:
    """쿼리가 스스로 고른 표기는 PostgreSQL이 적은 대로 간다. 기본 로더는 이 글자를 "0:02:15"로 읽었다."""
    chosen = tool.run(
        "SELECT set_config('intervalstyle', 'iso_8601', false) AS style, INTERVAL '2 mons 15 days' AS gap"
    )
    assert chosen.rows == (("iso_8601", "P2M15D"),)
    assert tool.run("SELECT INTERVAL '2 mons 15 days' AS gap").rows == (("2 mons 15 days",),)


def test_only_the_cursor_of_the_tool_reads_intervals_as_text(tool: SqlTool, loaded: AgentDb) -> None:
    """로더는 도구가 여는 커서에만 건다. 같은 연결의 다른 커서는 psycopg의 기본값대로 timedelta를 받는다."""
    assert tool.run("SELECT INTERVAL '1 day' AS gap").rows == (("1 day",),)
    assert loaded.agent.execute("SELECT INTERVAL '1 day'").fetchone() == (timedelta(days=1),)


@pytest.mark.parametrize(
    "query",
    [
        "INSERT INTO apt_trade (apt_nm) VALUES ('x')",
        "UPDATE apt_trade SET apt_nm = 'x'",
        "DELETE FROM apt_trade",
        "WITH gone AS (DELETE FROM apt_trade RETURNING 1) SELECT count(*) FROM gone",
        "SELECT 1; SELECT 2",
        "SELECT 1; DELETE FROM apt_trade",
        "SET statement_timeout = 0",
        "EXPLAIN SELECT 1",
        "CREATE TEMP TABLE t (x int)",
        "COMMIT",
        "SELECT * FROM apt_trade FOR UPDATE",
        "SELECT * FROM load_log",
    ],
)
def test_statements_other_than_one_select_come_back_as_errors(tool: SqlTool, loaded: AgentDb, query: str) -> None:
    result = tool.run(query)
    assert not result.ok and result.error and result.sqlstate
    assert json.loads(result.to_model_text()) == {"error": result.error, "sqlstate": result.sqlstate}
    # 표는 그대로이고, 같은 연결로 다음 쿼리가 된다.
    assert loaded.owner.execute("SELECT count(*), count(DISTINCT apt_nm) FROM apt_trade").fetchone() == (5, 1)
    assert tool.run("SELECT 1 AS one").rows == ((1,),)


def test_each_call_runs_in_a_read_only_transaction(tool: SqlTool) -> None:
    assert tool.run("SELECT current_setting('transaction_read_only')").rows == (("on",),)


def test_read_only_refuses_a_write_that_privileges_allow(tool: SqlTool, loaded: AgentDb) -> None:
    """②(읽기 전용)가 ①(계정의 권한)과 따로 막는 것이 있다.

    커서는 SELECT만 받으므로 쓰기는 함수 호출로만 시도할 수 있다. large object를 만드는 함수는 PUBLIC에 열려 있어
    SELECT만 가진 계정도 부를 수 있다. 도구 밖에서는 되고(남지 않게 되돌린다), 도구 안에서는 거절된다.
    """
    write = "SELECT lo_from_bytea(0, 'x'::bytea) > 0"
    with loaded.agent.transaction(force_rollback=True):
        assert loaded.agent.execute(write).fetchone() == (True,)
    assert tool.run(write).sqlstate == "25006"  # read_only_sql_transaction


def test_read_only_holds_for_an_account_that_may_write(loaded: AgentDb) -> None:
    """계정의 권한이 잘못 넓어져도 ②는 남는다. 무엇이든 쓸 수 있는 적재 계정의 연결로 도구를 돌려 본다.

    nextval은 ROLLBACK으로 되돌아가지 않는 쓰기라서, 언제나 ROLLBACK하는 것만으로는 막지 못한다.
    """
    tool = SqlTool(loaded.owner)
    sequence = "pg_get_serial_sequence('apt_trade', 'trade_id')::regclass"
    before = loaded.owner.execute(f"SELECT pg_sequence_last_value({sequence})").fetchone()
    assert tool.run(f"SELECT nextval({sequence})").sqlstate == "25006"
    assert tool.run("SELECT trade_id FROM apt_trade FOR UPDATE").sqlstate == "25006"
    assert loaded.owner.execute(f"SELECT pg_sequence_last_value({sequence})").fetchone() == before


def test_other_table_is_refused_by_privilege(tool: SqlTool) -> None:
    result = tool.run("SELECT count(*) FROM load_log")
    assert result.sqlstate == "42501"  # insufficient_privilege


def test_slow_query_is_cancelled(loaded: AgentDb) -> None:
    tool = SqlTool(loaded.agent, SqlLimits(statement_timeout_ms=200))
    result = tool.run("SELECT pg_sleep(5)")
    assert result.sqlstate == "57014"  # query_canceled
    assert result.elapsed_s < 2.0
    assert tool.run("SELECT 1 AS one").ok


@pytest.mark.parametrize("more", ["", ", 1 / (random() * 0)::int", ", repeat('1', 5000)::json"])
def test_elapsed_time_is_measured_however_the_call_ends(tool: SqlTool, more: str) -> None:
    assert tool.run(f"SELECT pg_sleep(0.1){more}").elapsed_s > 0.05


def test_query_cannot_lift_its_own_timeout(loaded: AgentDb) -> None:
    tool = SqlTool(loaded.agent, SqlLimits(statement_timeout_ms=200))
    result = tool.run("SELECT set_config('statement_timeout', '0', false), pg_sleep(5)")
    assert result.sqlstate == "57014"
    assert result.elapsed_s < 2.0


def test_session_settings_do_not_outlive_the_call(tool: SqlTool, loaded: AgentDb) -> None:
    before = loaded.agent.execute("SELECT current_setting('work_mem'), current_setting('search_path')").fetchone()
    changed = tool.run("SELECT set_config('work_mem', '1GB', false), set_config('search_path', 'pg_catalog', false)")
    assert changed.ok
    after = loaded.agent.execute("SELECT current_setting('work_mem'), current_setting('search_path')").fetchone()
    assert after == before
    assert tool.run("SELECT count(*) FROM apt_trade").ok  # search_path가 그대로라 표를 찾는다


def test_every_call_ends_outside_a_transaction(tool: SqlTool, loaded: AgentDb) -> None:
    for query in ("SELECT 1", "SELECT no_such_column FROM apt_trade"):
        tool.run(query)
        assert loaded.agent.info.transaction_status == psycopg.pq.TransactionStatus.IDLE


@pytest.mark.parametrize(
    ("more", "ok"), [("", True), (", 1 / (random() * 0)::int", False), (", repeat('1', 5000)::json", False)]
)
def test_session_advisory_lock_is_released_after_the_call(tool: SqlTool, loaded: AgentDb, more: str, ok: bool) -> None:
    """잠금을 잡은 쿼리가 DB 오류나 파이썬이 옮기지 못하는 값으로 끝나도 푼다."""
    lock_id = uuid.uuid4().int % 2**31
    assert tool.run(f"SELECT pg_advisory_lock({lock_id}){more}").ok is ok
    # 풀리지 않았다면 다른 연결(적재 계정)이 같은 번호를 잡지 못한다.
    assert loaded.owner.execute("SELECT pg_try_advisory_lock(%s)", (lock_id,)).fetchone()[0] is True
    loaded.owner.execute("SELECT pg_advisory_unlock(%s)", (lock_id,))


def test_lost_connection_is_raised_not_reported_as_a_query_error(loaded: AgentDb) -> None:
    conn = loaded.connect_agent()
    tool = SqlTool(conn)
    pid = conn.info.backend_pid
    loaded.owner.execute("SELECT pg_terminate_backend(%s)", (pid,))
    with pytest.raises(psycopg.OperationalError):
        tool.run("SELECT 1")
    assert conn.closed


def test_tool_needs_an_autocommit_connection(loaded: AgentDb) -> None:
    conn = loaded.connect_agent()
    try:
        conn.autocommit = False
        with pytest.raises(ValueError, match="autocommit"):
            SqlTool(conn)
    finally:
        conn.close()


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, None),
        (True, True),
        (7, 7),
        (1.5, 1.5),
        (float("nan"), "nan"),
        (Decimal("84.9800"), 84.98),
        (Decimal(12000), 12000),
        (Decimal("NaN"), "NaN"),
        (Decimal("1." + "0" * 300), 1),  # 소수 자리만 길고 값은 정수다
        (Decimal("9" * 200), int("9" * 200)),  # 칸의 상한과 같은 자릿수
        (date(2024, 7, 15), "2024-07-15"),
        (["a", 1], '["a", 1]'),
        ("글자", "글자"),
    ],
)
def test_cell_conversion(value: object, expected: object) -> None:
    cell, clipped = _to_cell(value, 200)
    assert cell == expected and type(cell) is type(expected)
    assert clipped is False


@pytest.mark.parametrize(
    ("value", "text"),
    [
        (Decimal("9" * 201), "9" * 201),
        (Decimal("-" + "9" * 200), "-" + "9" * 200),  # 부호까지 201자다
        (int("9" * 201), "9" * 201),  # json에서 온 정수
        (Decimal("1E+131071"), "1" + "0" * 131_071),  # numeric의 가장 큰 자릿수
        (Decimal("1" + "0" * 400 + ".5"), "1" + "0" * 400 + ".5"),  # 실수로 옮기면 무한대다
    ],
)
def test_number_longer_than_a_cell_becomes_clipped_text(value: int | Decimal, text: str) -> None:
    assert _to_cell(value, 200) == (text[:200] + CLIPPED, True)


def test_number_too_big_for_a_float_is_written_in_full_when_it_fits() -> None:
    assert _to_cell(Decimal("1" + "0" * 400 + ".5"), 1_000) == ("1" + "0" * 400 + ".5", False)
    assert _to_cell(Decimal("9" * 400), 1_000) == (int("9" * 400), False)


def test_model_text_is_json_with_types() -> None:
    result = SqlResult(query="q", columns=("이름", "값"), rows=(("가", 1), ("나", None)), notes=("메모",))
    assert json.loads(result.to_model_text()) == {
        "columns": ["이름", "값"],
        "rows": [["가", 1], ["나", None]],
        "row_count": 2,
        "truncated": False,
        "notes": ["메모"],
    }
    assert "가" in result.to_model_text()  # 한글을 \\u로 바꾸지 않는다


def test_tool_spec_states_the_real_limits() -> None:
    limits = SqlLimits(statement_timeout_ms=3_000, max_rows=7, max_calls=4, max_cell_chars=33)
    spec = tool_spec(limits)
    assert spec["name"] == TOOL_NAME and spec["strict"] is True
    for text in ("3초", "7행", "4번", "33자"):
        assert text in spec["description"]
    assert spec["input_schema"] == {
        "type": "object",
        "properties": {"query": {"type": "string", "description": "실행할 SELECT 문 하나"}},
        "required": ["query"],
        "additionalProperties": False,
    }


def test_default_limits_are_the_decided_starting_values() -> None:
    limits = SqlLimits()
    assert (limits.statement_timeout_ms, limits.max_rows, limits.max_calls) == (5_000, 50, 6)
