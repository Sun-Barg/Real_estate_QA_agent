"""채점기에서 v0.3에 고친 규칙: 요청이 원인인 오류, 열의 일대일 짝짓기, 정답의 빈 값, 행의 순서를 보지 않는 문항,
글자로 적은 숫자의 근거 일치. DB와 모델을 쓰지 않는다. v0.2부터 있던 규칙의 시험은 test_evaluate_grade.py에 있다.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest
from fake_set import COUNT, MEAN, MONTH, NAME, make_question
from test_evaluate_grade import SQL, answered, grounded, never, reruns, table

from real_estate_qa_agent.evaluate.grade import (
    REQUEST_ERROR_STATUS,
    Failure,
    Grounding,
    grade,
    right_as_numbers,
)
from real_estate_qa_agent.questions.spec import MAX_ANY_ORDER_ROWS, RowOrder
from real_estate_qa_agent.sqltool import SqlResult

SEVEN = make_question("A01")  # 정답: 거래 건수 7


# ---- 오류로 끝난 실행(v0.3 채점 규칙 4)


def failed(status: int | None, *, attempt: int, earlier_calls: int = 0) -> dict[str, Any]:
    """오류로 끝난 실행의 기록에서 채점기가 읽는 부분. 마지막 모델 요청이 status로 실패했다."""
    error = {"name": "가짜 오류", "status": status, "type": None, "code": None, "message": "가짜", "request_id": None}
    calls = [{"error": None}] * earlier_calls + [{"error": error}]
    return {"outcome": "error", "answer": None, "attempt": attempt, "calls": calls}


def test_request_error_after_a_rerun_is_a_wrong_answer() -> None:
    assert REQUEST_ERROR_STATUS == 400
    result = grade(SEVEN, failed(400, attempt=2), never)
    assert (result.correct, result.failure, result.grounding) == (False, Failure.BAD_REQUEST, None)
    # SQL을 몇 번 돌린 뒤의 요청이 거절돼도 같다.
    assert grade(SEVEN, failed(400, attempt=2, earlier_calls=3), never).failure is Failure.BAD_REQUEST


def test_request_error_that_was_not_run_again_is_still_an_error() -> None:
    """한 번만 돌린 것은 실행기가 끝에 다시 돌린다. 그때까지는 분모에서 빼는 '오류'다."""
    assert grade(SEVEN, failed(400, attempt=1), never).failure is Failure.ERROR


@pytest.mark.parametrize("status", [None, 404, 408, 409, 413, 429, 500, 503, 504, 529])
def test_other_errors_stay_out_of_the_rate(status: int | None) -> None:
    """서버 쪽 오류, 한도, 연결 오류(상태가 없다)는 다시 돌린 뒤에도 '오류'다."""
    assert grade(SEVEN, failed(status, attempt=2), never).failure is Failure.ERROR


def test_error_record_without_calls_is_an_error() -> None:
    assert grade(SEVEN, {"outcome": "error", "answer": None, "attempt": 2, "calls": []}, never).failure is Failure.ERROR
    assert grade(SEVEN, {"outcome": "error", "answer": None}, never).failure is Failure.ERROR


def test_only_runs_that_ended_in_an_error_are_read_as_request_errors() -> None:
    """앞의 요청이 400이었어도 다른 모양으로 끝난 실행은 그 모양대로 채점한다."""
    record = {**failed(400, attempt=2), "outcome": "truncated"}
    assert grade(SEVEN, record, never).failure is Failure.TRUNCATED


# ---- 열의 일대일 짝짓기(v0.3 채점 규칙 1)

TWICE = make_question("A02", (COUNT, COUNT), ((120, 120),))  # 값이 같은 두 열을 묻는 문항


def test_one_column_cannot_answer_two() -> None:
    whole = grade(TWICE, answered((120, 120)), reruns(table((120, 120))))
    assert (whole.correct, whole.matched, whole.extra_columns) == (True, (1, 2), 0)
    one = grade(TWICE, answered((120,)), reruns(table((120,))))
    assert (one.correct, one.failure, one.matched, one.extra_columns) == (False, Failure.WRONG_RESULT, (1, None), 0)
    other = grade(TWICE, answered((120, 999)), reruns(table((120, 120))))
    assert (other.failure, other.matched, other.extra_columns) == (Failure.WRONG_COPY, (1, None), 1)


def test_text_number_is_not_read_twice() -> None:
    """글자로 적은 숫자를 숫자로 읽어 줄 때도 답의 열 하나는 정답의 열 하나와만 짝짓는다."""
    question = make_question("B01", (NAME, COUNT), (("202112", 202112),))
    one = answered(("202112",))
    assert not right_as_numbers(question, one, grade(question, one, reruns(table(("202112",)))))
    both = answered(("202112", "202112"))
    assert right_as_numbers(question, both, grade(question, both, reruns(table(("202112", 202112)))))


# ---- 정답의 빈 값(v0.3 채점 규칙 2)

MONTHS = make_question("D01", (MONTH, COUNT, MEAN), ((1, 3, 84.25), (2, 0, None), (3, 5, 59.96)))


def test_empty_gold_value_needs_a_null() -> None:
    rows = ((1, 3, 84.3), (2, 0, None), (3, 5, 60.0))
    right = grade(MONTHS, answered(*rows), reruns(table(*MONTHS.rows)))
    assert (right.correct, right.matched, right.grounding) == (True, (2, 3), Grounding.ROUNDED)
    zero = ((1, 3, 84.3), (2, 0, 0), (3, 5, 60.0))
    wrong = grade(MONTHS, answered(*zero), reruns(table(*MONTHS.rows)))
    assert (wrong.correct, wrong.failure, wrong.matched) == (False, Failure.WRONG_COPY, (2, None))
    assert not right_as_numbers(MONTHS, answered(*zero), wrong)


# ---- 행의 순서를 보지 않는 문항

BY_GU = replace(
    make_question("B01", (NAME, COUNT), (("가온구", 12), ("나래구", 7), ("다솜구", 7))), row_order=RowOrder.ANY
)
IN_ORDER = replace(BY_GU, row_order=RowOrder.GIVEN)


def test_question_that_cannot_ask_for_an_order() -> None:
    rows = (("다솜구", 7), ("가온구", 12), ("나래구", 7))
    free = grade(BY_GU, answered(*rows), reruns(table(*rows)))
    assert (free.correct, free.matched, free.grounding) == (True, (1, 2), Grounding.EXACT)
    strict = grade(IN_ORDER, answered(*rows), reruns(table(*rows)))
    assert (strict.correct, strict.failure) == (False, Failure.WRONG_RESULT)


def test_any_order_is_used_for_the_sql_result_and_text_numbers_too() -> None:
    result = table(("다솜구", 7), ("가온구", 12), ("나래구", 7))
    # 적은 SQL의 결과는 순서만 다른 정답인데 답의 표에서 값 하나를 잘못 옮겼다.
    copied = grade(BY_GU, answered(("다솜구", 7), ("가온구", 21), ("나래구", 7)), reruns(result))
    assert copied.failure is Failure.WRONG_COPY
    texts = answered(("다솜구", "7"), ("가온구", "12"), ("나래구", "7"))
    as_text = grade(BY_GU, texts, reruns(result))
    assert (as_text.failure, as_text.grounding) == (Failure.WRONG_COPY, Grounding.AS_NUMBERS)
    assert right_as_numbers(BY_GU, texts, as_text)
    assert not right_as_numbers(IN_ORDER, texts, grade(IN_ORDER, texts, reruns(result)))


def test_any_order_is_used_for_the_grounding_too() -> None:
    """순서를 말하지 않은 질문의 답은 SQL이 돌려준 순서와 다르게 옮겨 적었어도 그 SQL에서 나온 것이다."""
    result = table(("다솜구", 7, 84.25), ("가온구", 12, 59.96), ("나래구", 7, 114.9))
    moved = answered(("가온구", 12, 59.96), ("나래구", 7, 114.9), ("다솜구", 7, 84.25))
    assert grade(BY_GU, moved, reruns(result)).grounding is Grounding.EXACT
    assert grade(IN_ORDER, moved, reruns(result)).grounding is Grounding.MISMATCH
    # 순서를 맞춘 뒤의 가까움은 순서대로 견줄 때와 같은 규칙으로 정한다.
    rounded = answered(("가온구", 12, 60.0), ("나래구", 7, 114.9), ("다솜구", 7, 84.3))
    assert grade(BY_GU, rounded, reruns(result)).grounding is Grounding.ROUNDED
    # 건수가 다른 구에 붙은 답은 행을 어떻게 늘어놓아도 결과와 같아지지 않는다.
    mixed = answered(("가온구", 7, 59.96), ("나래구", 12, 114.9), ("다솜구", 7, 84.25))
    assert grade(BY_GU, mixed, reruns(result)).grounding is Grounding.MISMATCH


def test_grounding_of_a_long_answer_is_read_in_the_written_order() -> None:
    """늘어놓는 순서를 모두 견주는 것은 정한 행 수까지만이다. 25행이면 끝나지 않는다."""
    rows = [(f"{n}번구", n) for n in range(MAX_ANY_ORDER_ROWS + 1)]
    moved = [rows[1], rows[0], *rows[2:]]
    assert grade(BY_GU, answered(*rows), reruns(table(*rows))).grounding is Grounding.EXACT
    assert grade(BY_GU, answered(*moved), reruns(table(*rows))).grounding is Grounding.MISMATCH
    assert grade(BY_GU, answered(*moved[:-1]), reruns(table(*rows[:-1]))).grounding is Grounding.EXACT


def test_any_order_does_not_forgive_wrong_rows() -> None:
    rows = (("다솜구", 12), ("가온구", 7), ("나래구", 7))  # 건수가 다른 구에 붙었다
    result = grade(BY_GU, answered(*rows), reruns(table(*rows)))
    assert (result.correct, result.failure) == (False, Failure.WRONG_RESULT)


# ---- 글자로 적은 숫자의 근거 일치(v0.3 채점 규칙 5)


@pytest.mark.parametrize(
    ("value", "source", "expected"),
    [
        ("7", 7, "as_numbers"),
        (" 7 ", 7, "as_numbers"),
        ("1,234,567", 1_234_567, "as_numbers"),  # 숫자로 바꿔 읽는 법은 right_as_numbers와 같다
        ("84.3", 84.25, "as_numbers"),  # 글자로 적었고 반올림도 했다
        ("84.25", 84.25, "as_numbers"),
        ("8", 7, "mismatch"),
        ("7건", 7, "mismatch"),
        ("07", 7, "mismatch"),
        ("", 7, "mismatch"),
        ("84.31", 84.25, "mismatch"),
        # 결과가 글자인 칸은 전과 같다. 글자끼리, 또는 결과의 글자를 숫자로 적은 답은 적힌 글자가 같으면 그대로 같다.
        ("202112", "202112", "exact"),
        (202112, "202112", "exact"),
        (202112, "202111", "mismatch"),
        ("7", None, "mismatch"),
        ("7", True, "mismatch"),
    ],
)
def test_text_number_against_the_result_of_its_sql(value: Any, source: Any, expected: str) -> None:
    assert grounded(((value,),), table((source,))) == expected


def test_farthest_cell_names_the_table() -> None:
    source = table(("가", 7, 84.25), ("나", 9, 59.96))
    assert grounded((("가", 7, 84.3), ("나", 9, 60.0)), source) == "rounded"
    assert grounded((("가", "7", 84.3), ("나", 9, 60.0)), source) == "as_numbers"  # 반올림한 열보다 먼 것으로 센다
    assert grounded((("가", "7", 84.25), ("나", "9", 59.96)), source) == "as_numbers"
    assert grounded((("가", "7", 84.3), ("나", 9, 61.0)), source) == "mismatch"


def test_text_number_answer_is_wrong_and_counted_apart() -> None:
    record = answered(("7",))
    result = grade(SEVEN, record, reruns(table((7,))))
    assert (result.correct, result.failure, result.grounding) == (False, Failure.WRONG_COPY, Grounding.AS_NUMBERS)
    assert right_as_numbers(SEVEN, record, result)


def test_result_that_cannot_be_the_source_of_text_numbers() -> None:
    assert grounded((("7",),), SqlResult(query=SQL, error="가짜 오류")) == "mismatch"
