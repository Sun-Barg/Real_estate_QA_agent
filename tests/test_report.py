"""결과 파일(report) 시험. DB를 쓰는 시험은 임시 스키마에서 돈다(conftest.py의 db_conn)."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import psycopg
import pytest
from fakes import items_for, unit_with

from real_estate_qa_agent import db, report
from real_estate_qa_agent.cache import UnitKey
from real_estate_qa_agent.errors import SchemaMismatchError
from real_estate_qa_agent.regions import SEOUL_GU

SQL_EXAMPLES = Path(__file__).resolve().parents[1] / "sql" / "examples"
REPORT_PATHS = [SQL_EXAMPLES / name for name in report.REPORT_SQL]
NOW = datetime(2026, 12, 20, 0, 30, tzinfo=UTC)
A = UnitKey("11110", "202407")
B = UnitKey("11110", "202406")
C = UnitKey("11680", "202407")


@pytest.mark.parametrize(
    "value,expected",
    [
        (None, ""),
        (datetime(2026, 12, 19, 12, 0, tzinfo=UTC), "2026-12-19 21:00:00+09:00"),
        (date(2024, 7, 15), "2024-07-15"),
        (61250.5, "61250.5"),
        (61000.0, "61000"),
        (1234567.0, "1234567"),
        (Decimal("95.3"), "95.3"),
        (376512, "376512"),
        ("서울 서초구 | 종로구", "서울 서초구 \\| 종로구"),
    ],
)
def test_format_cell(value: object, expected: str) -> None:
    assert report.format_cell(value) == expected


def test_report_sql_files_exist() -> None:
    assert all(path.is_file() for path in REPORT_PATHS)
    assert "01_monthly_trades_by_gu.sql" not in report.REPORT_SQL  # 2,050행이라 넣지 않는다


def section(text: str, name: str) -> str:
    """결과 글에서 '## name' 절 하나."""
    return text.split(f"## {name}\n", 1)[1].split("\n## ", 1)[0]


def section_rows(text: str, name: str) -> list[dict[str, str]]:
    """name 절의 표를 {열: 값} 목록으로 읽는다. 표의 첫 두 줄은 머리와 구분선이다."""
    table = [line for line in section(text, name).splitlines() if line.startswith("| ")]
    header = [cell.strip() for cell in table[0].strip("|").split("|")]
    return [dict(zip(header, (cell.strip() for cell in line.strip("|").split("|")), strict=True)) for line in table[2:]]


@pytest.fixture
def conn(db_conn: psycopg.Connection) -> psycopg.Connection:
    db.ensure_schema(db_conn, SEOUL_GU)
    items = items_for(A, 3, rgstDate="24.09.30")
    items[0].update(cdealType="O", cdealDay="24.08.01", rgstDate=" ")
    db.replace_unit(db_conn, *unit_with(A, items))
    db.replace_unit(db_conn, *unit_with(A, items))  # 같은 단위를 두 번 넣어도 한 벌만 남는다
    db.replace_unit(db_conn, *unit_with(C, items_for(C, 1, dealAmount="20,000")))
    db.replace_unit(db_conn, *unit_with(B, items_for(B, 1, dealingGbn=" ")))  # 거래유형이 빈 앞 달
    return db_conn


def test_report_counts(conn: psycopg.Connection) -> None:
    text = report.build_report(conn, REPORT_PATHS, now=NOW)
    assert text.startswith("# 적재 결과\n")
    assert "- 만든 때: 2026-12-20 09:30 (한국 시간)" in text
    for name in report.REPORT_SQL:
        assert f"## {name}\n" in text
        assert (SQL_EXAMPLES / name).read_text(encoding="utf-8").strip() in text  # 쿼리 원문도 남긴다

    [summary] = section_rows(text, "04_load_summary.sql")
    assert (summary["units"], summary["regions"]) == ("3", "2")
    assert (summary["first_deal_ym"], summary["last_deal_ym"]) == ("202406", "202407")
    assert (summary["trades"], summary["cancelled"], summary["not_cancelled"]) == ("5", "1", "4")
    assert summary["load_records"] == "4"
    assert (summary["min_loads_per_unit"], summary["max_loads_per_unit"]) == ("1", "2")
    assert summary["last_fetched_at"] == "2026-12-19 21:00:00+09:00"

    assert section_rows(text, "02_load_check.sql") == []
    assert "결과: 0행" in section(text, "02_load_check.sql")

    [year] = section_rows(text, "05_yearly_trades.sql")
    assert (year["deal_year"], year["trades"], year["cancelled"], year["not_cancelled"]) == ("2024", "5", "1", "4")
    assert year["median_amount_manwon"] == "12000"  # 해제 건을 뺀 12,000 셋과 20,000 하나

    coverage = {row["column_name"]: row for row in section_rows(text, "06_field_coverage.sql")}
    assert set(coverage) == {"dealing_gbn", "estate_agent_sgg_nm", "sler_gbn", "buyer_gbn", "rgst_date"}
    dealing = coverage["dealing_gbn"]
    assert (dealing["first_deal_ym"], dealing["rows_before"], dealing["rows_since"]) == ("202407", "1", "4")
    assert dealing["filled_pct_since"] == "100.0"
    rgst = coverage["rgst_date"]  # 해제되지 않은 거래만: 202407에 셋(둘에 등기일자), 202406에 하나
    assert (rgst["first_deal_ym"], rgst["rows_before"], rgst["rows_since"], rgst["filled_since"]) == (
        "202407",
        "1",
        "3",
        "2",
    )
    assert rgst["filled_pct_since"] == "66.7"

    [days] = section_rows(text, "07_days_after_contract.sql")
    assert (days["not_cancelled"], days["with_rgst_date"], days["rgst_date_pct"]) == ("4", "2", "50.0")
    assert days["median_days_to_rgst"] == "77"  # 2024-07-15 → 2024-09-30
    assert (days["cancelled"], days["with_cdeal_day"], days["median_days_to_cdeal"]) == ("1", "1", "17")
    assert (days["rgst_before_deal"], days["cdeal_before_deal"]) == ("0", "0")

    shapes = {(row["column_name"], row["shape"]): row["n"] for row in section_rows(text, "03_value_shapes.sql")}
    assert shapes[("cdeal_day", "2024")] == "1"
    assert shapes[("cdeal_day", "(빈 값)")] == "4"
    assert shapes[("rgst_date", "2024")] == "2"


def test_report_refuses_old_table(conn: psycopg.Connection) -> None:
    conn.execute("ALTER TABLE apt_trade RENAME COLUMN cdeal_day TO cdeal_day_raw")
    with pytest.raises(SchemaMismatchError, match="cdeal_day"):
        report.build_report(conn, REPORT_PATHS, now=NOW)
