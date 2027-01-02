"""적재 결과를 Markdown 파일 하나로 쓴다.

    uv run python -m real_estate_qa_agent.report --out results/v0.4/load_summary.md

sql/examples/의 요약 SQL을 정해진 순서로 돌리고, 쿼리 원문과 결과 표를 함께 적는다. README의 숫자는
이 파일에서 옮긴다. Windows PowerShell 5.1의 리다이렉트(>, *>)는 UTF-16으로 저장하고 psql 출력의 한글이
깨지므로(2026-12-19 확인), 결과는 Python이 UTF-8로 직접 쓴다. 네트워크와 인증키를 쓰지 않는다.

쓸 파일(--out)은 꼭 적어야 하고, 이미 있는 파일이면 쓰지 않고 멈춘다. v0.2까지는 적지 않으면
results/v0.1/load_summary.md에 썼다. 그 파일은 태그 v0.1의 숫자를 낸 결과라서, 데이터가 달라진 DB에서 인자 없이
돌리면 README가 가리키는 숫자의 근거가 말없이 바뀌었다.
"""

from __future__ import annotations

import argparse
import logging
from collections.abc import Sequence
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import psycopg

from . import __version__, db, paths
from .config import load_settings
from .errors import IngestError
from .logs import configure_logging

log = logging.getLogger("real_estate_qa_agent")

# 한국 시간. 1988년 뒤로 서머타임이 없어 고정 +09:00으로 충분하고, Windows에서도 tzdata 없이 돈다.
KST = timezone(timedelta(hours=9), "KST")
DEFAULT_SQL_DIR = Path("sql/examples")  # 저장소 맨 위에서 읽는다
# 결과 파일에 넣는 SQL과 그 순서. 01(구별·계약월별 건수)은 2,050행이라 넣지 않는다.
REPORT_SQL = (
    "04_load_summary.sql",
    "02_load_check.sql",
    "05_yearly_trades.sql",
    "06_field_coverage.sql",
    "07_days_after_contract.sql",
    "03_value_shapes.sql",
)


def format_cell(value: object) -> str:
    """표의 칸 하나. 빈 값은 빈칸, 시각은 한국 시간, 실수는 지수 표기 없이 적는다."""
    if value is None:
        return ""
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            value = value.astimezone(KST)
        return value.isoformat(sep=" ", timespec="seconds")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, float):
        return format(Decimal(format(value, ".15g")), "f")  # .15g만 쓰면 아주 작거나 큰 값이 지수로 나온다
    return str(value).replace("|", "\\|").replace("\n", " ")


def markdown_table(columns: Sequence[str], rows: Sequence[Sequence[object]]) -> list[str]:
    lines = [
        "| " + " | ".join(format_cell(name) for name in columns) + " |",
        "|" + "|".join(" --- " for _ in columns) + "|",
    ]
    lines += ["| " + " | ".join(format_cell(value) for value in row) + " |" for row in rows]
    return lines


def build_report(conn: psycopg.Connection, sql_paths: Sequence[Path], *, now: datetime) -> str:
    """SQL마다 쿼리 원문과 결과 표를 적은 Markdown 글을 돌려준다."""
    db.check_trade_table(conn)
    server = conn.execute("SHOW server_version").fetchone()[0]
    lines = [
        "# 적재 결과",
        "",
        f"- 만든 때: {now.astimezone(KST):%Y-%m-%d %H:%M} (한국 시간)",
        f"- 만든 명령: `python -m real_estate_qa_agent.report` (real_estate_qa_agent {__version__})",
        f"- DB: PostgreSQL {server}",
        "- 아래 표는 각 SQL의 결과를 손대지 않고 옮긴 것이다. 시각은 한국 시간(+09:00)으로 적었다.",
    ]
    for path in sql_paths:
        query = path.read_text(encoding="utf-8").strip()
        cursor = conn.execute(query)
        if cursor.description is None:
            raise IngestError(f"{path.name}: 결과 표를 돌려주지 않는 SQL입니다")
        columns = [column.name for column in cursor.description]
        rows = cursor.fetchall()
        lines += ["", f"## {path.name}", "", "```sql", query, "```", "", f"결과: {len(rows)}행", ""]
        lines += markdown_table(columns, rows)
    return "\n".join(lines) + "\n"


def refuse_existing(path: Path) -> None:
    """있는 결과 파일은 어느 판의 숫자를 낸 근거일 수 있어 덮어쓰지 않는다."""
    if path.exists():
        raise IngestError(
            f"이미 있는 파일입니다: {path.as_posix()}. 덮어쓰지 않습니다. --out에 다른 이름을 적어 주세요."
        )


def write_new(path: Path, text: str) -> None:
    """결과 파일 하나를 새로 쓴다. "x"는 파일이 있으면 열지 않아, 먼저 본 뒤에 생긴 파일도 덮어쓰지 않는다."""
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("x", encoding="utf-8", newline="\n") as file:
            file.write(text)
    except FileExistsError:
        raise IngestError(f"이미 있는 파일입니다: {path.as_posix()}. 덮어쓰지 않습니다.") from None


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m real_estate_qa_agent.report",
        description="DB의 적재 결과를 요약 SQL로 세어 Markdown 파일 하나로 쓴다. 네트워크를 쓰지 않는다.",
    )
    parser.add_argument("--out", type=Path, required=True, help="쓸 파일. 이미 있는 파일이면 쓰지 않고 멈춘다")
    parser.add_argument("--sql-dir", type=Path, help=f"SQL 폴더 (기본 저장소의 {DEFAULT_SQL_DIR.as_posix()})")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    settings = load_settings()
    configure_logging(settings.secrets())
    try:
        refuse_existing(args.out)  # DB를 세기 전에 먼저 본다
        sql_dir = args.sql_dir if args.sql_dir is not None else paths.from_root(DEFAULT_SQL_DIR)
        sql_paths = [sql_dir / name for name in REPORT_SQL]
        missing = [path.as_posix() for path in sql_paths if not path.is_file()]
        if missing:
            raise IngestError(f"SQL 파일을 찾지 못했습니다: {', '.join(missing)}.")
        with db.connect(settings.db) as conn:
            text = build_report(conn, sql_paths, now=datetime.now(KST))
        write_new(args.out, text)
    except IngestError as exc:
        log.error("%s", exc)
        return 1
    except psycopg.errors.UndefinedTable as exc:
        log.error("표가 없습니다. 먼저 load를 돌리세요: %s", exc)
        return 1
    except psycopg.OperationalError as exc:
        log.error("DB에 연결하지 못했습니다. docker compose up -d --wait로 DB를 띄웠는지 확인하세요: %s", exc)
        return 1
    log.info("결과 파일을 썼습니다: %s", args.out.as_posix())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
