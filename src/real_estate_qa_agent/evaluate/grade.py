"""채점기: 기록과 정답만으로 맞았는지, 틀렸으면 어느 갈래인지, 답의 표가 답에 적힌 SQL에서 나왔는지를 가린다.

채점은 프로그램만 한다. 같은 기록을 다시 채점하면 같은 결과가 나온다. 모델을 부르지 않고, DB는 답에 적힌 SQL을 다시
돌리는 데만 쓴다(에이전트와 같은 계정, 같은 제한).

맞음(결정 7): status가 정답과 같고, 정답의 status가 '답함'인 문항에서는 표도 정답과 맞다(questions/compare.py). 정답의
status가 '해당 거래 없음'이나 '범위 밖'인 문항은 status만 본다. v0.2에서는 여섯째 범주가 그런 문항이었고, v0.3에서는
한 종류 안에 둘이 섞인다. 열 이름은 채점하지 않는다(2026-12-26에 정한 것. 값 둘 이상을 묻는 문항의 답은 결과를 정리할
때 사람이 읽어 이름이 뒤바뀐 답의 수를 따로 적는다).

실패 갈래(결정 9와 2026-12-22에 정한 것 1, v0.3 채점 규칙 4): Failure에 적은 순서대로 먼저 맞는 것 하나를 붙인다. 'SQL
결과 틀림'의 세부 원인은 손으로 붙인다(causes.py).

오류로 끝난 실행(v0.3 채점 규칙 4): 실행기가 한 번 다시 돌린다. 다시 돌린 것도 오류로 끝났는데 그 오류가 에이전트가
보낸 요청이 원인인 것(HTTP 400)이면 '요청 오류'이고 틀린 답으로 센다. 그 밖의 오류(서버 쪽 오류, 한도, 연결)는
'오류'이고 정답률의 분모에서 뺀다. v0.2에서는 둘 다 분모에서 뺐다.

글자로 적은 숫자(2026-12-24에 정한 것 2): 숫자 열에 842 대신 "842"를 적은 답은 틀린 답이다. 그것만 아니면 맞았을
답인지는 따로 알려 주고(right_as_numbers), 맞고 틀림은 바꾸지 않는다.

근거 일치(결정 7과 2026-12-22에 정한 것 2, v0.3 채점 규칙 5): status가 '답함'인 답만 본다. 답에 적힌 SQL을 다시 돌린
결과와 행 수가 같고, 답의 열마다 값이 모두 같은 열이 결과에 있으면 일치다. 숫자는 답에 적힌 자릿수로 반올림해 같아도
일치로 보되 따로 센다. 결과의 숫자를 글자로 적은 답("842")은 숫자로 읽어야 같은 것이라 이것도 따로 센다(v0.2에서는
'그대로 같음'으로 셌다). 행은 순서대로 견주고, 행의 순서를 보지 않는 문항에서는 여기서도 순서를 보지 않는다. 맞았는지와는
다른 숫자이고 통과 기준에 넣지 않는다.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from itertools import permutations
from typing import Any

from ..answer import Answer, Status
from ..graph import Outcome
from ..questions.compare import matched_columns, same_table, same_value
from ..questions.spec import MAX_ANY_ORDER_ROWS, Column, Kind, Question
from ..sqltool import Cell, SqlResult


class Failure(StrEnum):
    """실패 갈래. BAD_REQUEST와 WRONG_ 셋을 뺀 일곱은 실행이 끝난 모양(graph.Outcome)과 값이 같다."""

    ERROR = "error"  # 오류로 끝났고 요청이 원인이 아니다. 정답률의 분모에서 빼는 것은 이 갈래뿐이다
    BAD_REQUEST = "bad_request"  # 다시 돌린 것도 요청이 원인인 오류(HTTP 400)로 끝났다. 틀린 답으로 센다
    REFUSAL = "refusal"
    TRUNCATED = "truncated"
    BAD_FORMAT = "bad_format"
    SCHEMA_FAILED = "schema_failed"
    OTHER_STOP = "other_stop"
    CALL_LIMIT = "call_limit"
    WRONG_STATUS = "wrong_status"  # status가 정답과 다르다
    WRONG_COPY = "wrong_copy"  # 적은 SQL의 결과는 정답과 맞는데 답의 표가 다르다
    WRONG_RESULT = "wrong_result"  # 나머지: SQL의 결과가 정답과 다르다


FAILURE_LABELS: dict[Failure, str] = {
    Failure.ERROR: "오류",
    Failure.BAD_REQUEST: "요청 오류",
    Failure.REFUSAL: "모델의 거절",
    Failure.TRUNCATED: "잘림",
    Failure.BAD_FORMAT: "형식 깨짐",
    Failure.SCHEMA_FAILED: "스키마 불일치",
    Failure.OTHER_STOP: "그 밖의 멈춤",
    Failure.CALL_LIMIT: "호출 한도 초과",
    Failure.WRONG_STATUS: "범위 판단 틀림",
    Failure.WRONG_COPY: "옮겨 적기 틀림",
    Failure.WRONG_RESULT: "SQL 결과 틀림",
}


class Grounding(StrEnum):
    """답의 표와, 답에 적힌 SQL을 다시 돌린 결과를 견준 것."""

    EXACT = "exact"
    ROUNDED = "rounded"
    AS_NUMBERS = "as_numbers"  # 결과의 숫자를 글자로 적었다. 숫자로 읽으면 같다(반올림해 같은 것까지)
    MISMATCH = "mismatch"


GROUNDING_LABELS: dict[Grounding, str] = {
    Grounding.EXACT: "그대로 같음",
    Grounding.ROUNDED: "반올림하면 같음",
    Grounding.AS_NUMBERS: "글자로 적은 숫자를 숫자로 읽으면 같음",
    Grounding.MISMATCH: "다름",
}

# 에이전트가 보낸 요청이 원인인 오류의 HTTP 상태. Claude API 문서의 오류 목록에서 400(invalid_request_error)은 요청의
# 모양이나 내용에 문제가 있다는 것이다(2026-12-26에 읽음). 지출 한도에 닿아도 400이 오는데, 그런 오류는 실행기가 오류의
# 글로 알아보고 실행 전체를 멈추며 시도로 세지 않는다(runner.fatal). 글이 바뀌면 놓칠 수 있으므로, '요청 오류'가 나오면
# 기록에 남은 오류의 글을 읽어 확인한다.
REQUEST_ERROR_STATUS = 400


@dataclass(frozen=True)
class Grade:
    correct: bool
    failure: Failure | None = None  # 맞았으면 None
    # 채점하는 정답 열마다 답의 몇 번째 열과 맞았는지(1부터). status만 채점했거나 답이 없으면 빈 묶음이다.
    matched: tuple[int | None, ...] = ()
    # 정답의 어느 열과도 짝이 없는 답의 열 수. 한 칸짜리 정답은 남는 열과 우연히 맞을 수 있어 적어 둔다.
    extra_columns: int = 0
    grounding: Grounding | None = None  # status가 '답함'인 답에만 있다


def answer_of(record: Mapping[str, Any]) -> Answer:
    saved = record["answer"]
    return Answer(
        status=Status(saved["status"]),
        sql=saved["sql"],
        columns=tuple(saved["columns"]),
        rows=tuple(tuple(row) for row in saved["rows"]),
        answer_text=saved["answer_text"],
    )


# 숫자 하나만 적은 글자. 천 단위 쉼표는 있어도 되고, 단위나 다른 글자가 붙은 것("3건")은 들지 않는다.
_NUMBER_TEXT = re.compile(r"-?(0|[1-9][0-9]*|[1-9][0-9]{0,2}(,[0-9]{3})+)(\.[0-9]+)?")


def _as_number(value: Cell) -> Cell | Decimal:
    """글자로 적은 숫자를 숫자로 바꾼다. 그 밖의 값은 그대로 준다."""
    if isinstance(value, str) and _NUMBER_TEXT.fullmatch(value.strip()):
        return Decimal(value.strip().replace(",", ""))
    return value


# 답의 값과 SQL 결과의 값이 얼마나 가까운지. 큰 것이 가깝다. 표의 가까움은 가장 먼 칸이 정한다.
_CLOSENESS = (Grounding.MISMATCH, Grounding.AS_NUMBERS, Grounding.ROUNDED, Grounding.EXACT)
_EXACT, _ROUNDED, _AS_NUMBERS, _APART = 3, 2, 1, 0


def _closeness(value: Cell, source: Cell) -> int:
    """답의 값과 SQL 결과의 값: 그대로 같으면 3, 답에 적힌 자릿수로 반올림해 같으면 2, 글자로 적은 숫자를 숫자로 읽어야
    같으면(반올림해 같은 것까지) 1, 다르면 0."""
    if value is None or source is None or isinstance(value, bool) or isinstance(source, bool):
        return _EXACT if value is source else _APART
    if isinstance(value, str) and not isinstance(source, str):
        # 결과는 숫자인데 답은 글자다. 맞고 틀림에서 틀린 답이므로(compare.same_value) 여기서도 같다고 세지 않는다.
        number = _as_number(value)
        return _APART if isinstance(number, str) else min(_AS_NUMBERS, _closeness(number, source))
    if isinstance(value, str) or isinstance(source, str):
        return _EXACT if str(value).strip() == str(source).strip() else _APART
    written, exact = Decimal(str(value)), Decimal(str(source))
    if written == exact:
        return _EXACT
    digits = max(0, -written.as_tuple().exponent)
    return _ROUNDED if abs(written - exact) <= Decimal(5).scaleb(-digits - 1) else _APART


def grounding(answer: Answer, result: SqlResult | None, *, any_order: bool = False) -> Grounding:
    """답의 표가 그 SQL의 결과에서 나왔는지. result는 답에 적힌 SQL을 다시 돌린 것이고, 적은 SQL이 없으면 None이다.

    any_order면 답의 행을 늘어놓는 순서 가운데 결과와 가장 가까운 것으로 본다. 순서를 말하지 않은 질문에서는 모델이 행을
    다른 순서로 옮겨 적어도 되고, ORDER BY가 없는 SQL은 다시 돌린 결과의 순서가 달라질 수 있다. 답이
    MAX_ANY_ORDER_ROWS행을 넘으면(정답의 행 수와 다른 틀린 답이다) 적힌 순서대로만 본다.
    """
    if result is None or not result.ok or result.truncated or len(result.rows) != len(answer.rows):
        return Grounding.MISMATCH

    def closest(rows: Sequence[Sequence[Cell]], column: int) -> int:
        """답의 열 하나와 가장 가까운 결과 열의 가까움. 열의 가까움은 그 열에서 가장 먼 행이 정한다."""
        return max(
            (
                min(
                    (_closeness(row[column], got[j]) for row, got in zip(rows, result.rows, strict=True)),
                    default=_EXACT,
                )
                for j in range(len(result.columns))
            ),
            default=_APART,
        )

    def whole(rows: Sequence[Sequence[Cell]]) -> int:
        """행을 이 순서로 늘어놓은 답의 표와 결과의 가까움. 가장 먼 열이 정한다."""
        return min((closest(rows, column) for column in range(len(answer.columns))), default=_EXACT)

    found = whole(answer.rows)
    if any_order and len(answer.rows) <= MAX_ANY_ORDER_ROWS:
        for rows in permutations(answer.rows):
            if found == _EXACT:
                break
            found = max(found, whole(rows))
    return _CLOSENESS[found]


def _request_error(record: Mapping[str, Any]) -> bool:
    """다시 돌린 실행이 요청이 원인인 오류로 끝났는지. 한 번만 돌린 것은 실행기가 다시 돌릴 것이라 아직 '오류'다."""
    calls = record.get("calls") or []
    error = calls[-1].get("error") if calls else None
    return record.get("attempt", 1) > 1 and bool(error) and error.get("status") == REQUEST_ERROR_STATUS


def grade(question: Question, record: Mapping[str, Any], rerun: Callable[[str], SqlResult]) -> Grade:
    """기록 하나를 채점한다. rerun은 답에 적힌 SQL을 에이전트와 같은 제한으로 돌리는 함수다(SqlTool.run)."""
    outcome = Outcome(record["outcome"])
    if outcome is Outcome.ERROR and _request_error(record):
        return Grade(correct=False, failure=Failure.BAD_REQUEST)
    if outcome is not Outcome.ANSWER:
        return Grade(correct=False, failure=Failure(outcome.value))
    answer = answer_of(record)
    result: SqlResult | None = None
    grounded: Grounding | None = None
    if answer.status is Status.ANSWERED:
        result = rerun(answer.sql) if answer.sql else None
        grounded = grounding(answer, result, any_order=question.any_order)
    if answer.status is not question.status:
        return Grade(correct=False, failure=Failure.WRONG_STATUS, grounding=grounded)
    if question.status is not Status.ANSWERED:
        return Grade(correct=True)

    matched = matched_columns(question.columns, question.rows, answer.rows, any_order=question.any_order)
    labels = sum(column.kind is Kind.LABEL for column in question.columns)
    found = {place for place in matched if place is not None}
    failure: Failure | None = None
    if not same_table(question.columns, question.rows, answer.rows, any_order=question.any_order):
        # SQL이 오류를 냈으면 결과의 표가 비어 있어 정답과 같을 수 없다.
        copied_wrong = result is not None and same_table(
            question.columns, question.rows, result.rows, any_order=question.any_order
        )
        failure = Failure.WRONG_COPY if copied_wrong else Failure.WRONG_RESULT
    return Grade(
        correct=failure is None,
        failure=failure,
        matched=matched,
        extra_columns=max(0, len(answer.columns) - len(found) - labels),
        grounding=grounded,
    )


def _same_read_as_number(column: Column, gold: Cell, value: Cell) -> bool:
    """적힌 그대로 같거나, 글자로 적은 숫자를 숫자로 바꿔 읽으면 같은지. 글자로 맞던 칸은 그대로 맞는다."""
    return same_value(column, gold, value) or same_value(column, gold, _as_number(value))


def right_as_numbers(question: Question, record: Mapping[str, Any], result: Grade) -> bool:
    """틀렸다고 채점한 답이, 글자로 적은 숫자를 숫자로 바꿔 읽으면 맞는 답인지. result는 이 기록을 채점한 것이다."""
    if result.failure not in (Failure.WRONG_COPY, Failure.WRONG_RESULT):
        return False
    rows = answer_of(record).rows
    return same_table(question.columns, question.rows, rows, any_order=question.any_order, same=_same_read_as_number)
