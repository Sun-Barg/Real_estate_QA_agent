"""채점기: 기록과 정답만으로 맞았는지, 틀렸으면 어느 갈래인지, 답의 표가 답에 적힌 SQL에서 나왔는지를 가린다.

채점은 프로그램만 한다. 같은 기록을 다시 채점하면 같은 결과가 나온다. 모델을 부르지 않고, DB는 답에 적힌 SQL을 다시
돌리는 데만 쓴다(에이전트와 같은 계정, 같은 제한).

맞음(결정 7): status가 정답과 같고, 앞 다섯 범주에서는 표도 정답과 맞다(questions/compare.py). 여섯째 범주는 status만
본다.

실패 갈래(결정 9와 2026-12-22에 정한 것 1): Failure에 적은 순서대로 먼저 맞는 것 하나를 붙인다. 'SQL 결과 틀림'의
세부 원인은 손으로 붙인다(causes.py).

글자로 적은 숫자(2026-12-24에 정한 것 2): 숫자 열에 842 대신 "842"를 적은 답은 틀린 답이다. 그것만 아니면 맞았을
답인지는 따로 알려 주고(right_as_numbers), 맞고 틀림은 바꾸지 않는다.

근거 일치(결정 7과 2026-12-22에 정한 것 2): status가 '답함'인 답만 본다. 답에 적힌 SQL을 다시 돌린 결과와 행 수가 같고,
답의 열마다 값이 모두 같은 열이 결과에 있으면 일치다. 숫자는 답에 적힌 자릿수로 반올림해 같아도 일치로 보되 따로
센다. 맞았는지와는 다른 숫자이고 통과 기준에 넣지 않는다.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from typing import Any

from ..answer import Answer, Status
from ..graph import Outcome
from ..questions.compare import matched_columns, same_table
from ..questions.spec import Kind, Question
from ..sqltool import Cell, SqlResult


class Failure(StrEnum):
    """실패 갈래. 앞의 일곱은 실행이 끝난 모양(graph.Outcome)과 값이 같다."""

    ERROR = "error"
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
    MISMATCH = "mismatch"


GROUNDING_LABELS: dict[Grounding, str] = {
    Grounding.EXACT: "그대로 같음",
    Grounding.ROUNDED: "반올림하면 같음",
    Grounding.MISMATCH: "다름",
}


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


def _closeness(value: Cell, source: Cell) -> int:
    """답의 값과 SQL 결과의 값: 그대로 같으면 2, 답에 적힌 자릿수로 반올림해 같으면 1, 다르면 0."""
    if value is None or source is None or isinstance(value, bool) or isinstance(source, bool):
        return 2 if value is source else 0
    if isinstance(value, str) or isinstance(source, str):
        return 2 if str(value).strip() == str(source).strip() else 0
    written, exact = Decimal(str(value)), Decimal(str(source))
    if written == exact:
        return 2
    digits = max(0, -written.as_tuple().exponent)
    return 1 if abs(written - exact) <= Decimal(5).scaleb(-digits - 1) else 0


def grounding(answer: Answer, result: SqlResult | None) -> Grounding:
    """답의 표가 그 SQL의 결과에서 나왔는지. result는 답에 적힌 SQL을 다시 돌린 것이고, 적은 SQL이 없으면 None이다."""
    if result is None or not result.ok or result.truncated or len(result.rows) != len(answer.rows):
        return Grounding.MISMATCH

    def best(column: int) -> int:
        """답의 열 하나와 가장 가까운 결과 열의 가까움. 열의 가까움은 그 열에서 가장 먼 행이 정한다."""
        return max(
            (
                min(
                    (_closeness(row[column], got[j]) for row, got in zip(answer.rows, result.rows, strict=True)),
                    default=2,
                )
                for j in range(len(result.columns))
            ),
            default=0,
        )

    closeness = min((best(column) for column in range(len(answer.columns))), default=2)
    return (Grounding.MISMATCH, Grounding.ROUNDED, Grounding.EXACT)[closeness]


def grade(question: Question, record: Mapping[str, Any], rerun: Callable[[str], SqlResult]) -> Grade:
    """기록 하나를 채점한다. rerun은 답에 적힌 SQL을 에이전트와 같은 제한으로 돌리는 함수다(SqlTool.run)."""
    outcome = Outcome(record["outcome"])
    if outcome is not Outcome.ANSWER:
        return Grade(correct=False, failure=Failure(outcome.value))
    answer = answer_of(record)
    result: SqlResult | None = None
    grounded: Grounding | None = None
    if answer.status is Status.ANSWERED:
        result = rerun(answer.sql) if answer.sql else None
        grounded = grounding(answer, result)
    if answer.status is not question.status:
        return Grade(correct=False, failure=Failure.WRONG_STATUS, grounding=grounded)
    if question.status is not Status.ANSWERED:
        return Grade(correct=True)

    matched = matched_columns(question.columns, question.rows, answer.rows)
    labels = sum(column.kind is Kind.LABEL for column in question.columns)
    found = {place for place in matched if place is not None}
    failure: Failure | None = None
    if not same_table(question.columns, question.rows, answer.rows):
        # SQL이 오류를 냈으면 결과의 표가 비어 있어 정답과 같을 수 없다.
        copied_wrong = result is not None and same_table(question.columns, question.rows, result.rows)
        failure = Failure.WRONG_COPY if copied_wrong else Failure.WRONG_RESULT
    return Grade(
        correct=failure is None,
        failure=failure,
        matched=matched,
        extra_columns=max(0, len(answer.columns) - len(found) - labels),
        grounding=grounded,
    )


# 숫자 하나만 적은 글자. 천 단위 쉼표는 있어도 되고, 단위나 다른 글자가 붙은 것("3건")은 들지 않는다.
_NUMBER_TEXT = re.compile(r"-?(0|[1-9][0-9]*|[1-9][0-9]{0,2}(,[0-9]{3})+)(\.[0-9]+)?")


def _as_number(value: Cell) -> Cell | Decimal:
    """글자로 적은 숫자를 숫자로 바꾼다. 그 밖의 값은 그대로 준다."""
    if isinstance(value, str) and _NUMBER_TEXT.fullmatch(value.strip()):
        return Decimal(value.strip().replace(",", ""))
    return value


def right_as_numbers(question: Question, record: Mapping[str, Any], result: Grade) -> bool:
    """틀렸다고 채점한 답이, 글자로 적은 숫자를 숫자로 바꿔 읽으면 맞는 답인지. result는 이 기록을 채점한 것이다."""
    if result.failure not in (Failure.WRONG_COPY, Failure.WRONG_RESULT):
        return False
    # 바꾼 열을 원래 열 옆에 나란히 붙여 다시 견준다. 남는 열은 보지 않으므로 글자로 맞던 열은 그대로 맞는다.
    rows = [(*row, *map(_as_number, row)) for row in answer_of(record).rows]
    return same_table(question.columns, question.rows, rows)
