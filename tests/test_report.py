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
        (0.00005, "0.00005"),
        (-0.00005, "-0.00005"),
        (1e15, "1000000000000000"),
        (0.1 + 0.2, "0.3"),
        (Decimal("95.3"), "95.3"),
        (376512, "376512"),
        ("서울 서초구 | 종로구", "서울 서초구 \\| 종로구"),
    ],
)
def test_format_cell(value: object, expected: str) -> None:
    assert report.format_cell(value) == expected


def test_bar_in_a_column_name_does_not_split_the_column() -> None:
    assert report.markdown_table(["a|b", "c"], [["x|y", 1]])[::2] == ["| a\\|b | c |", "| x\\|y | 1 |"]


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


# ---- 명령줄


@pytest.fixture
def empty_db(db_conn: psycopg.Connection, monkeypatch: pytest.MonkeyPatch) -> None:
    """표만 있는 임시 스키마. 명령이 여는 연결도 그 스키마를 보게 한다(PGOPTIONS는 libpq가 읽는 변수다)."""
    db.ensure_schema(db_conn, SEOUL_GU)
    schema = db_conn.execute("SELECT current_schema()").fetchone()[0]
    monkeypatch.setenv("PGOPTIONS", f"-c search_path={schema}")


def test_command_needs_the_file_to_write() -> None:
    """v0.2까지는 적지 않으면 results/v0.1/load_summary.md(태그 v0.1의 숫자를 낸 파일)에 덮어썼다."""
    with pytest.raises(SystemExit) as caught:
        report.main([])
    assert caught.value.code == 2


def test_command_writes_a_new_file_wherever_it_runs(
    empty_db: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """SQL 폴더는 저장소 맨 위에서 찾는다. --out에 적어 준 상대 경로는 명령을 돌린 폴더에서 읽는다."""
    monkeypatch.chdir(tmp_path)
    assert report.main(["--out", "new/load_summary.md"]) == 0
    text = (tmp_path / "new" / "load_summary.md").read_text(encoding="utf-8")
    assert text.startswith("# 적재 결과\n") and all(f"## {name}\n" in text for name in report.REPORT_SQL)


def test_command_does_not_overwrite_a_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    """있는 결과 파일은 어느 판의 숫자를 낸 근거일 수 있다. DB를 세기 전에 보고 멈춘다."""
    out = tmp_path / "load_summary.md"
    out.write_text("앞서 쓴 결과", encoding="utf-8")
    monkeypatch.setenv("POSTGRES_PORT", "1")  # DB에 닿기 전에 멈추므로 이 값은 쓰이지 않는다
    assert report.main(["--out", str(out)]) == 1
    assert "이미 있는 파일입니다" in capsys.readouterr().err
    assert out.read_text(encoding="utf-8") == "앞서 쓴 결과"


def test_file_that_appears_while_counting_is_not_overwritten(
    empty_db: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    out = tmp_path / "load_summary.md"

    def slow(conn: psycopg.Connection, sql_paths: list[Path], *, now: datetime) -> str:
        out.write_text("세는 사이에 다른 창이 쓴 결과", encoding="utf-8")
        return "새 결과"

    monkeypatch.setattr(report, "build_report", slow)
    assert report.main(["--out", str(out)]) == 1
    assert "이미 있는 파일입니다" in capsys.readouterr().err
    assert out.read_text(encoding="utf-8") == "세는 사이에 다른 창이 쓴 결과"


def test_sql_folder_given_on_the_command_line_must_hold_the_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("POSTGRES_PORT", "1")  # DB에 닿기 전에 멈추므로 이 값은 쓰이지 않는다
    assert report.main(["--out", "load_summary.md", "--sql-dir", "nowhere"]) == 1
    assert "SQL 파일을 찾지 못했습니다: nowhere/" in capsys.readouterr().err
    assert not (tmp_path / "load_summary.md").exists()
