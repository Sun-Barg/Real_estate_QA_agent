"""run_sql 도구: 모델이 쓴 SQL을 제한 아래에서 실행한다(v0.2 결정 3).

모델이 쓴 SQL이 그대로 실행되므로 막는 장치는 DB 쪽에 둔다. 제한 다섯 겹 가운데 이 파일이 거는 것은 셋이다.

- ② 호출마다 트랜잭션을 읽기 전용으로 열고, 성공이든 오류든 끝나면 ROLLBACK한다.
- ③ 같은 트랜잭션에서 SET LOCAL statement_timeout을 건다.
- ④ 쿼리를 서버 쪽 커서(DECLARE ... CURSOR FOR 쿼리)로 연다. 커서는 SELECT류 한 문장만 받으므로 SET, EXPLAIN,
  INSERT, 여러 문장은 PostgreSQL이 오류로 거절한다. 행은 max_rows + 1개만 가져와서 더 있는지만 알아낸다
  (결과를 다 받은 뒤에 자르지 않는다).

①(SELECT 권한만 가진 전용 계정)은 role.py가 만들고 확인하며, ⑤(질문 하나의 호출 수)는 graph.py가 센다.

계정에 기본값으로 걸어 두는 읽기 전용과 시간 제한은 세션이 SET으로 풀 수 있어 방어선으로 세지 않는다.
②와 ③을 호출마다 다시 거는 이유다. PostgreSQL 18.7에서 본 것(2026-12-22):

- 쿼리 안에서 set_config()로 statement_timeout을 0으로 바꿔도 이미 시작된 문장은 원래 제한에서 취소됐다.
- 읽기 전용은 쿼리가 시작된 뒤에는 풀 수 없었다.
- set_config(..., false)로 세션 설정을 바꾼 것은 ROLLBACK으로 되돌아갔다.
- pg_advisory_lock()으로 잡은 세션 잠금은 ROLLBACK 뒤에도 남았다. 적재가 쓰는 잠금 번호를 잡으면 연결이
  닫힐 때까지 load가 막힌다. 그래서 호출이 끝날 때마다 이 연결의 세션 잠금을 모두 푼다.

같은 내용을 tests/test_sqltool.py가 확인한다. 막지 않는 것도 있다. SELECT만 가진 계정도 PUBLIC에 열린 함수는
부를 수 있다(예: pg_sleep은 시간 제한이 끊고, pg_logical_emit_message는 WAL에 기록을 남긴다). docs/design.md의
'알려진 한계'에 적었다.

DB 오류(문법, 권한, 시간 초과)는 예외로 올리지 않고 SqlResult.error에 담아 돌려준다. 모델이 오류 글을 보고
쿼리를 고칠 수 있게 하려는 것이다. 연결이 끊긴 것은 쿼리의 오류가 아니므로 그대로 올린다.
"""

from __future__ import annotations

import json
import math
import time
from dataclasses import dataclass
from datetime import date
from datetime import time as clock_time
from decimal import Decimal
from typing import Any

import psycopg
from psycopg import sql

# 결과의 칸 하나. JSON으로 그대로 옮길 수 있는 값만 쓴다.
Cell = str | int | float | bool | None

TOOL_NAME = "run_sql"
_CURSOR_NAME = "reqa_run_sql"
_CLIP_MARK = "…(잘림)"


@dataclass(frozen=True)
class SqlLimits:
    """도구의 제한값. 5초, 50행, 6번은 결정 3의 출발값이고, dev 문항으로 본 뒤 시험 세트를 돌리기 전에 굳힌다.

    칸 길이와 결과 글 길이의 상한은 코드를 쓰면서 더했다. 행 수만 막으면 칸 하나에 수백만 자가 담긴 결과가
    그대로 모델에게 간다(SELECT repeat('가', 5000000)은 도구 밖에서 0.05 ~ 0.06초에 500만 자를 돌려줬다).
    v0.1 데이터에서 가장 긴 글자 값은 32자(단지명)이고, SELECT * FROM apt_trade의 50행은 어느 행이 오든 결과 글로
    12,111 ~ 15,062자다(행 하나가 225 ~ 296자. 376,512행을 모두 세었다, 2026-12-22). 그래서 두 상한은 보통의
    결과를 자르지 않는다.
    """

    statement_timeout_ms: int = 5_000
    max_rows: int = 50
    max_calls: int = 6
    max_cell_chars: int = 200
    max_result_chars: int = 20_000


@dataclass(frozen=True)
class SqlResult:
    """run_sql 호출 하나의 결과. 오류가 났으면 error에 글이 있고 표는 비어 있다."""

    query: str
    columns: tuple[str, ...] = ()
    rows: tuple[tuple[Cell, ...], ...] = ()
    truncated: bool = False  # max_rows보다 행이 더 있었다
    clipped_cells: int = 0  # 길어서 잘라 낸 칸의 수
    notes: tuple[str, ...] = ()
    error: str | None = None
    sqlstate: str | None = None
    elapsed_s: float = 0.0

    @property
    def ok(self) -> bool:
        return self.error is None

    def to_model_text(self) -> str:
        """모델에게 돌려주는 글. JSON이라 값의 형(숫자, 글자, 빈 값)이 그대로 보인다."""
        if self.error is not None:
            payload: dict[str, Any] = {"error": self.error}
            if self.sqlstate:
                payload["sqlstate"] = self.sqlstate
        else:
            payload = {
                "columns": list(self.columns),
                "rows": [list(row) for row in self.rows],
                "row_count": len(self.rows),
                "truncated": self.truncated,
            }
        if self.notes:
            payload["notes"] = list(self.notes)
        return json.dumps(payload, ensure_ascii=False, allow_nan=False)


def tool_spec(limits: SqlLimits) -> dict[str, Any]:
    """Anthropic API에 넘기는 도구 정의. 숫자는 limits에서 가져와 설명과 실제 제한이 어긋나지 않게 한다."""
    seconds = limits.statement_timeout_ms / 1000
    return {
        "name": TOOL_NAME,
        "description": (
            "PostgreSQL에 SELECT 문 하나를 읽기 전용으로 실행하고 결과를 JSON으로 돌려준다. "
            "한 번에 한 문장만 된다(SET, EXPLAIN, 여러 문장은 오류가 난다). "
            f"실행이 {seconds:g}초를 넘으면 취소된다. "
            f"결과는 앞의 {limits.max_rows}행까지만 돌려주고, 더 있으면 truncated가 true다. "
            f"칸 하나는 {limits.max_cell_chars}자까지만 돌려준다. "
            f"질문 하나에 {limits.max_calls}번까지 부를 수 있고, 오류가 난 호출도 센다."
        ),
        # strict: 도구 입력이 이 스키마를 따르게 한다(구조화 출력과 같은 장치).
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {"query": {"type": "string", "description": "실행할 SELECT 문 하나"}},
            "required": ["query"],
            "additionalProperties": False,
        },
    }


def _to_cell(value: object, max_chars: int) -> tuple[Cell, bool]:
    """DB에서 온 값을 JSON에 담을 값으로 바꾼다. 둘째 값은 길어서 잘랐는지다."""
    if value is None or isinstance(value, (bool, int)):
        return value, False
    if isinstance(value, float):
        return (value, False) if math.isfinite(value) else (str(value), False)
    if isinstance(value, Decimal):
        # numeric. 정수면 정수로, 아니면 실수로 옮긴다. NaN과 무한대는 JSON 숫자가 아니라서 글자로 둔다.
        if not value.is_finite():
            return str(value), False
        if value == value.to_integral_value():
            return int(value), False
        return float(value), False
    if isinstance(value, (date, clock_time)):  # datetime은 date의 하위 형이다
        return value.isoformat(), False
    if isinstance(value, (dict, list, tuple)):  # json, 배열
        text = json.dumps(value, ensure_ascii=False, default=str)
    else:
        text = str(value)
    if len(text) > max_chars:
        return text[:max_chars] + _CLIP_MARK, True
    return text, False


class SqlTool:
    """읽기 전용 계정의 연결 하나를 쥐고 run_sql 호출을 실행한다."""

    def __init__(self, conn: psycopg.Connection, limits: SqlLimits | None = None) -> None:
        if not conn.autocommit:
            # autocommit이 아니면 transaction()이 BEGIN 대신 SAVEPOINT를 써서 읽기 전용과 ROLLBACK이 걸리지 않는다.
            raise ValueError("SqlTool에는 autocommit으로 연 연결을 넘겨야 합니다")
        self._conn = conn
        self.limits = limits or SqlLimits()

    def run(self, query: str) -> SqlResult:
        """쿼리 하나를 제한 아래에서 실행한다. DB가 거절하거나 취소한 것은 error가 담긴 결과로 돌려준다."""
        started = time.perf_counter()
        try:
            columns, fetched = self._fetch(query)
        except psycopg.Error as exc:
            if self._conn.closed:
                raise
            return SqlResult(
                query=query,
                error=_error_text(exc),
                sqlstate=exc.sqlstate,
                elapsed_s=time.perf_counter() - started,
            )
        finally:
            self._release_session_locks()
        return self._shape(query, columns, fetched, time.perf_counter() - started)

    def _fetch(self, query: str) -> tuple[tuple[str, ...], list[tuple[Any, ...]]]:
        """읽기 전용 트랜잭션, 시간 제한, 서버 쪽 커서로 열 이름과 앞의 max_rows + 1행을 가져온다."""
        limits = self.limits
        # force_rollback: 블록이 오류 없이 끝나도 COMMIT하지 않고 ROLLBACK한다(②).
        with self._conn.transaction(force_rollback=True):
            self._conn.execute("SET TRANSACTION READ ONLY")
            self._conn.execute(
                sql.SQL("SET LOCAL statement_timeout = {}").format(sql.Literal(limits.statement_timeout_ms))
            )
            with self._conn.cursor(name=_CURSOR_NAME) as cursor:
                # 인자를 넘기지 않으므로 쿼리 안의 %는 그대로 간다(LIKE '%은마%').
                cursor.execute(query)
                fetched = cursor.fetchmany(limits.max_rows + 1)
                columns = tuple(column.name for column in cursor.description or ())
        return columns, fetched

    def _release_session_locks(self) -> None:
        """쿼리가 잡았을 수 있는 세션 advisory lock을 푼다. ROLLBACK으로는 풀리지 않는다."""
        if not self._conn.closed:
            self._conn.execute("SELECT pg_catalog.pg_advisory_unlock_all()")

    def _shape(
        self, query: str, columns: tuple[str, ...], fetched: list[tuple[Any, ...]], elapsed_s: float
    ) -> SqlResult:
        """가져온 행을 모델에게 줄 모양으로 만든다. 행 수, 칸 길이, 결과 글 길이의 상한을 여기서 건다."""
        limits = self.limits
        truncated = len(fetched) > limits.max_rows
        clipped = 0
        rows = []
        for record in fetched[: limits.max_rows]:
            cells = []
            for value in record:
                cell, was_clipped = _to_cell(value, limits.max_cell_chars)
                clipped += was_clipped
                cells.append(cell)
            rows.append(tuple(cells))
        notes = []
        if truncated:
            notes.append(
                f"결과가 {limits.max_rows}행보다 많아 앞의 {limits.max_rows}행만 보였다. "
                "전체가 필요하면 집계하거나 조건을 좁혀서 다시 실행한다."
            )
        if clipped:
            notes.append(f"{limits.max_cell_chars}자를 넘는 칸 {clipped}개를 잘랐다.")
        result = SqlResult(
            query=query,
            columns=columns,
            rows=tuple(rows),
            truncated=truncated,
            clipped_cells=clipped,
            notes=tuple(notes),
            elapsed_s=elapsed_s,
        )
        size = len(result.to_model_text())
        if size > limits.max_result_chars:
            return SqlResult(
                query=query,
                error=(
                    f"결과 글이 {size}자로 상한 {limits.max_result_chars}자를 넘어 돌려주지 않았다"
                    f"(열 {len(columns)}개, 행 {len(rows)}개). 필요한 열만 고르거나 집계해서 다시 실행한다."
                ),
                elapsed_s=elapsed_s,
            )
        return result


def _error_text(exc: psycopg.Error) -> str:
    """모델에게 보일 오류 글. PostgreSQL이 준 설명과 힌트만 쓰고 연결 정보는 넣지 않는다."""
    diag = exc.diag
    parts = [diag.message_primary or str(exc).strip() or type(exc).__name__]
    if diag.message_detail:
        parts.append(f"DETAIL: {diag.message_detail}")
    if diag.message_hint:
        parts.append(f"HINT: {diag.message_hint}")
    return " ".join(parts)
