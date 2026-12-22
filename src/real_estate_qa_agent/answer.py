"""답의 모양: 모델이 내는 JSON의 스키마, 그것을 읽는 일, 화면에 보이는 글(v0.2 결정 5, 12).

모델의 마지막 응답은 ANSWER_SCHEMA를 따르는 JSON 하나다(Claude API의 구조화 출력). 값은 다섯 가지다.

- status: 답함(answered), 해당 거래 없음(no_match), 범위 밖(out_of_scope)
- sql: 답 표를 만든 쿼리. 채점의 '근거 일치'가 이 쿼리를 다시 실행해 답 표와 견준다.
- columns, rows: 답 표
- answer_text: 답 글

스키마를 쓰면서 따른 것(Claude API 문서, 2026-12-22에 읽음):

- 값이 없을 수 있는 sql은 필수로 두고 null을 받는다. 필수인데 null을 받지 않으면 값이 없을 때 모델이 지어낼 수
  있고, 필수가 아니면 값이 있어도 빠뜨릴 수 있다고 문서가 적는다.
- rows는 사전의 배열이 아니라 배열의 배열이다. 키를 미리 적지 않은 객체는 구조화 출력에서 빈 객체로만 돌아온다고
  문서가 적는다(열 이름은 질문마다 달라 미리 적을 수 없다). 열 이름은 columns에 한 번만 적는다.
- 객체마다 additionalProperties를 false로 둔다(문서의 요구).
- 필수 속성은 스키마에 적은 순서대로 나온다. 그래도 값은 순서가 아니라 키로 읽는다.

API가 스키마를 지키게 하지만 그것만 믿지 않고 parse_answer()가 다시 확인한다. 스키마를 맞추지 못하고 끝나는
응답(stop_reason schema_enforcement_failed)이 있고, 스키마로는 적을 수 없는 조건(행의 칸 수가 열 수와 같다)도
있기 때문이다. 출처와 자료 범위, 틀릴 수 있다는 안내는 모델이 쓰지 않고 footer()가 붙인다. 모델이 빠뜨리거나
바꿔 쓸 수 없게 하려는 것이다.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from . import scope
from .report import markdown_table
from .sqltool import Cell


class Status(StrEnum):
    ANSWERED = "answered"
    NO_MATCH = "no_match"
    OUT_OF_SCOPE = "out_of_scope"


# 화면과 문서에 쓰는 이름(결정 5). 모델에게는 ASCII 값만 보인다.
STATUS_LABELS: dict[Status, str] = {
    Status.ANSWERED: "답함",
    Status.NO_MATCH: "해당 거래 없음",
    Status.OUT_OF_SCOPE: "범위 밖",
}

_KEYS = ("status", "sql", "columns", "rows", "answer_text")

# 속성의 순서는 모델이 쓰는 순서다. 쿼리와 표를 먼저 쓰고, 그것을 보고 답 글을 쓰게 answer_text를 끝에 둔다.
ANSWER_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "status": {"type": "string", "enum": [status.value for status in Status]},
        "sql": {"type": ["string", "null"]},
        "columns": {"type": "array", "items": {"type": "string"}},
        "rows": {
            "type": "array",
            "items": {"type": "array", "items": {"type": ["string", "number", "boolean", "null"]}},
        },
        "answer_text": {"type": "string"},
    },
    "required": list(_KEYS),
    "additionalProperties": False,
}


class AnswerFormatError(ValueError):
    """모델의 마지막 응답이 정한 모양이 아니다. 실패 유형의 '형식 깨짐'이다."""


@dataclass(frozen=True)
class Answer:
    status: Status
    sql: str | None
    columns: tuple[str, ...]
    rows: tuple[tuple[Cell, ...], ...]
    answer_text: str


def _is_cell(value: object) -> bool:
    if value is None or isinstance(value, (str, bool, int)):
        return True
    return isinstance(value, float) and math.isfinite(value)


def parse_answer(text: str) -> Answer:
    """모델이 낸 글을 Answer로 읽는다. 모양이 다르면 무엇이 다른지 적어 AnswerFormatError를 낸다."""
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise AnswerFormatError(f"JSON으로 읽을 수 없습니다: {exc}") from None
    if not isinstance(data, dict):
        raise AnswerFormatError("JSON 객체가 아닙니다")
    if set(data) != set(_KEYS):
        missing = sorted(set(_KEYS) - set(data))
        extra = sorted(set(data) - set(_KEYS))
        raise AnswerFormatError(f"키가 다릅니다(없는 키: {missing}, 정하지 않은 키: {extra})")

    status_text = data["status"]
    # 5.5까지의 모델은 enum 값의 대소문자를 다르게 낼 수 있어 대소문자를 가리지 말고 견주라고 문서가 적는다.
    if not isinstance(status_text, str) or status_text.lower() not in Status:
        raise AnswerFormatError(f"status가 정한 값이 아닙니다: {status_text!r}")
    sql = data["sql"]
    if sql is not None and not isinstance(sql, str):
        raise AnswerFormatError("sql이 글자도 null도 아닙니다")
    columns = data["columns"]
    if not isinstance(columns, list) or not all(isinstance(name, str) for name in columns):
        raise AnswerFormatError("columns가 글자의 배열이 아닙니다")
    rows = data["rows"]
    if not isinstance(rows, list):
        raise AnswerFormatError("rows가 배열이 아닙니다")
    for number, row in enumerate(rows, start=1):
        if not isinstance(row, list) or not all(_is_cell(value) for value in row):
            raise AnswerFormatError(f"rows의 {number}번째 행이 글자, 숫자, 참거짓, null의 배열이 아닙니다")
        if len(row) != len(columns):
            raise AnswerFormatError(f"rows의 {number}번째 행은 {len(row)}칸인데 columns는 {len(columns)}개입니다")
    answer_text = data["answer_text"]
    if not isinstance(answer_text, str) or not answer_text.strip():
        raise AnswerFormatError("answer_text가 비어 있습니다")
    return Answer(
        status=Status(status_text.lower()),
        sql=sql,
        columns=tuple(columns),
        rows=tuple(tuple(row) for row in rows),
        answer_text=answer_text.strip(),
    )


def footer() -> str:
    """답 뒤에 코드가 붙이는 안내: 자료의 출처와 범위, 개인 과제라는 것, 틀릴 수 있다는 것, 자문이 아니라는 것."""
    return (
        f"자료: {scope.DATA_SOURCE}. {scope.REGION_LABEL}, 계약월 {scope.FIRST_MONTH} ~ {scope.LAST_MONTH}, "
        f"{scope.FETCHED_ON}에 받은 것까지입니다.\n"
        "국토교통부, 공공데이터포털과 관계없는 개인 과제의 프로그램이 낸 답이고 틀릴 수 있습니다. "
        "중요한 판단에는 원문 자료를 직접 확인하세요. 법률·세무 자문이나 투자 권유가 아닙니다."
    )


def render_answer(answer: Answer) -> str:
    """화면에 보일 글. 답 글, 답 표, 실행한 SQL, 안내 순서다."""
    lines = [f"[{STATUS_LABELS[answer.status]}] {answer.answer_text}"]
    if answer.columns:
        lines += ["", *markdown_table(answer.columns, answer.rows)]
    if answer.sql:
        lines += ["", "답 표를 만든 SQL:", answer.sql.strip()]
    lines += ["", footer()]
    return "\n".join(lines)
