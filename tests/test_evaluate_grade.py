"""채점기 시험: 맞고 틀림, 실패 갈래, 근거 일치. DB와 모델을 쓰지 않는다.

답에 적힌 SQL을 다시 돌리는 함수 자리에는 정해 둔 결과를 내는 가짜를 끼운다.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from fake_set import COUNT, MEAN, MONTH, NAME, make_question

from real_estate_qa_agent.answer import Answer, Status
from real_estate_qa_agent.evaluate.grade import (
    FAILURE_LABELS,
    GROUNDING_LABELS,
    Failure,
    Grounding,
    grade,
    grounding,
    right_as_numbers,
)
from real_estate_qa_agent.graph import Outcome
from real_estate_qa_agent.questions.compare import same_table
from real_estate_qa_agent.sqltool import SqlResult

SQL = "SELECT 1"


def table(*rows: tuple, truncated: bool = False) -> SqlResult:
    width = len(rows[0]) if rows else 1
    return SqlResult(query=SQL, columns=tuple(f"c{n}" for n in range(width)), rows=rows, truncated=truncated)


def reruns(result: SqlResult) -> Callable[[str], SqlResult]:
    def run(query: str) -> SqlResult:
        assert query == SQL
        return result

    return run


def never(query: str) -> SqlResult:
    raise AssertionError("다시 돌리면 안 되는 SQL입니다")


def answered(*rows: tuple, status: str = "answered", sql: str | None = SQL) -> dict[str, Any]:
    """기록 한 줄에서 채점기가 읽는 부분."""
    columns = [f"열 {n}" for n in range(len(rows[0]))] if rows else []
    answer = {"status": status, "sql": sql, "columns": columns, "rows": [list(r) for r in rows], "answer_text": "글"}
    return {"outcome": "answer", "answer": answer}


SEVEN = make_question("A01")  # 정답: 거래 건수 7
TWO_ROWS = make_question("D01", (MONTH, NAME, MEAN), ((1, "가온타운", 84.25), (2, "나래마을", 59.96)))
OUTSIDE = make_question("F01", (), (), sql=None, status=Status.OUT_OF_SCOPE)
NOTHING = make_question("F08", (COUNT,), ((0,),), status=Status.NO_MATCH)


# ---- 맞는 답


def test_right_answer() -> None:
    result = grade(SEVEN, answered((7,)), reruns(table((7,))))
    assert (result.correct, result.failure, result.grounding) == (True, None, Grounding.EXACT)
    assert (result.matched, result.extra_columns) == ((1,), 0)


def test_column_order_and_extra_columns_do_not_matter_but_are_told() -> None:
    rows = ((84.3, "가온타운", 1, "서울"), (60.0, "나래마을", 2, "서울"))
    result = grade(TWO_ROWS, answered(*rows), reruns(table(*rows)))
    assert result.correct
    assert result.matched == (2, 1)  # 채점하는 정답 열(단지명, 평균)이 답의 몇 번째 열에 있는지
    assert result.extra_columns == 1  # 네 열에서 맞은 두 열과 달을 적은 열을 뺀 것


def test_answer_may_leave_out_the_label_column() -> None:
    rows = (("가온타운", 84.3), ("나래마을", 60.0))
    result = grade(TWO_ROWS, answered(*rows), reruns(table(*rows)))
    assert (result.correct, result.matched, result.extra_columns) == (True, (1, 2), 0)


@pytest.mark.parametrize(("question", "status"), [(OUTSIDE, "out_of_scope"), (NOTHING, "no_match")])
def test_sixth_category_is_graded_by_status_alone(question: Any, status: str) -> None:
    """표와 SQL에 무엇이 있든 보지 않는다."""
    result = grade(question, answered((999, "아무 값"), status=status), never)
    assert (result.correct, result.failure, result.grounding, result.matched) == (True, None, None, ())


# ---- 실패 갈래


@pytest.mark.parametrize("outcome", [outcome for outcome in Outcome if outcome is not Outcome.ANSWER])
def test_run_without_an_answer_fails_the_way_it_ended(outcome: Outcome) -> None:
    result = grade(SEVEN, {"outcome": outcome.value, "answer": None}, never)
    assert (result.correct, result.failure.value, result.grounding) == (False, outcome.value, None)


@pytest.mark.parametrize(
    ("question", "status"),
    [(SEVEN, "no_match"), (SEVEN, "out_of_scope"), (OUTSIDE, "answered"), (OUTSIDE, "no_match"), (NOTHING, "answered")],
)
def test_wrong_status(question: Any, status: str) -> None:
    """표가 정답과 같아도 status가 다르면 틀렸다. 여섯째 범주의 둘(범위 밖, 거래 없음)도 서로 다른 답이다."""
    rows = question.rows or ((7,),)
    result = grade(question, answered(*rows, status=status), reruns(table(*rows)))
    assert (result.correct, result.failure) == (False, Failure.WRONG_STATUS)
    assert (result.grounding is not None) is (status == "answered")


def test_right_sql_copied_wrong() -> None:
    result = grade(SEVEN, answered((8,)), reruns(table((7,))))
    assert (result.failure, result.grounding, result.matched) == (Failure.WRONG_COPY, Grounding.MISMATCH, (None,))


def test_wrong_sql_copied_right() -> None:
    result = grade(SEVEN, answered((8,)), reruns(table((8,))))
    assert (result.failure, result.grounding) == (Failure.WRONG_RESULT, Grounding.EXACT)
    assert (result.matched, result.extra_columns) == ((None,), 1)  # 짝이 없는 정답 열은 맞은 열로 세지 않는다


def test_tables_of_different_length_never_match() -> None:
    """채점하는 열이 하나도 없는 표라도 행 수가 다르면 다르다."""
    assert same_table((MONTH,), ((1,), (2,)), ((1,), (2,)))
    assert not same_table((MONTH,), ((1,), (2,)), ((1,),))


def test_missing_row_copied_from_a_right_sql() -> None:
    first, second = (1, "가온타운", 84.25), (2, "나래마을", 59.96)
    result = grade(TWO_ROWS, answered(first), reruns(table(first, second)))
    assert (result.failure, result.matched, result.grounding) == (Failure.WRONG_COPY, (None, None), Grounding.MISMATCH)


@pytest.mark.parametrize("sql", [None, ""])
def test_wrong_answer_without_sql(sql: str | None) -> None:
    result = grade(SEVEN, answered((8,), sql=sql), never)
    assert (result.failure, result.grounding) == (Failure.WRONG_RESULT, Grounding.MISMATCH)


def test_right_answer_without_sql_is_right_but_not_grounded() -> None:
    result = grade(SEVEN, answered((7,), sql=None), never)
    assert (result.correct, result.grounding) == (True, Grounding.MISMATCH)


def test_wrong_answer_with_broken_sql() -> None:
    result = grade(SEVEN, answered((8,)), reruns(SqlResult(query=SQL, error="가짜 오류")))
    assert (result.failure, result.grounding) == (Failure.WRONG_RESULT, Grounding.MISMATCH)


def test_empty_table_is_wrong() -> None:
    result = grade(SEVEN, answered(), reruns(table()))
    assert (result.correct, result.failure, result.extra_columns) == (False, Failure.WRONG_RESULT, 0)


def test_failures_and_labels_line_up() -> None:
    """갈래의 순서는 결정 9와 2026-12-22에 정한 것 1이다. 요약의 표가 이 순서로 나온다. '요청 오류'는 v0.3의 것이다."""
    assert list(FAILURE_LABELS) == list(Failure)
    assert list(FAILURE_LABELS.values()) == [
        "오류",
        "요청 오류",
        "모델의 거절",
        "잘림",
        "형식 깨짐",
        "스키마 불일치",
        "그 밖의 멈춤",
        "호출 한도 초과",
        "범위 판단 틀림",
        "옮겨 적기 틀림",
        "SQL 결과 틀림",
    ]
    ended = [failure.value for failure in Failure if failure is not Failure.BAD_REQUEST][:7]
    assert {outcome.value for outcome in Outcome} - {"answer"} == set(ended)
    assert list(GROUNDING_LABELS) == list(Grounding)


# ---- 글자로 적은 숫자


@pytest.mark.parametrize(
    ("question", "rows", "expected"),
    [
        (SEVEN, (("7",),), True),
        (SEVEN, ((" 7 ",),), True),
        (SEVEN, (("8",),), False),
        (SEVEN, ((8,),), False),
        (SEVEN, (("7건",),), False),  # 단위가 붙은 글자는 숫자로 읽지 않는다
        (SEVEN, (("07",),), False),
        (SEVEN, (("",),), False),
        (SEVEN, (("7",), ("7",)), False),  # 행 수가 다르면 글자 때문에 틀린 것이 아니다
        (TWO_ROWS, (("가온타운", "84.3"), ("나래마을", "60.0")), True),
        (TWO_ROWS, (("가온타운", 84.3), ("나래마을", "60.0")), True),  # 한 행만 글자로 적었어도 같다
        (TWO_ROWS, (("가온타운", "84.3"), ("다솜마을", "60.0")), False),  # 단지명도 틀렸다
        (make_question("A02", rows=((1_234_567,),)), (("1,234,567",),), True),
        (make_question("A02", rows=((1_234_567,),)), (("1234,567",),), False),  # 천 단위 쉼표가 아니다
        (make_question("A02", rows=((-5,),)), (("-5",),), True),
        (make_question("A02", (MEAN,), ((0.5,),)), (("0.5",),), True),
    ],
)
def test_answer_that_is_wrong_only_because_numbers_are_text(question: Any, rows: tuple, expected: bool) -> None:
    """2026-12-24에 정한 것 2. 채점은 틀린 답 그대로이고, 숫자로 바꿔 읽으면 맞는지만 따로 안다."""
    record, other = answered(*rows), ((0,) * len(question.columns),)
    for source, failure in ((question.rows, Failure.WRONG_COPY), (other, Failure.WRONG_RESULT)):
        result = grade(question, record, reruns(table(*source)))
        assert result.failure is failure
        assert right_as_numbers(question, record, result) is expected


def test_text_columns_keep_the_text_they_were_written_as() -> None:
    """숫자로만 된 글자가 정답인 열은 글자 그대로 견준다. 쉼표를 빼서 읽는 것은 숫자 열에만 뜻이 있다."""
    question = make_question("B01", (NAME, COUNT), (("1,001", 7),))
    record = answered(("1,001", "7"))
    assert right_as_numbers(question, record, grade(question, record, reruns(table(("1,001", 7)))))


def test_only_wrong_tables_are_read_again_as_numbers() -> None:
    """맞은 답과, 표가 아닌 까닭으로 틀린 답에는 뜻이 없다."""
    right = answered((7,))
    assert not right_as_numbers(SEVEN, right, grade(SEVEN, right, reruns(table((7,)))))
    other_status = answered(("7",), status="no_match")
    assert not right_as_numbers(SEVEN, other_status, grade(SEVEN, other_status, never))
    stopped = {"outcome": "truncated", "answer": None}
    assert not right_as_numbers(SEVEN, stopped, grade(SEVEN, stopped, never))


# ---- 근거 일치


def grounded(rows: tuple[tuple, ...], result: SqlResult | None) -> str:
    columns = tuple(f"열 {n}" for n in range(len(rows[0]) if rows else 0))
    return grounding(Answer(Status.ANSWERED, SQL, columns, rows, "글"), result).value


@pytest.mark.parametrize(
    ("value", "source", "expected"),
    [
        (7, 7, "exact"),
        (7, 7.0, "exact"),
        (84.25, 84.25, "exact"),
        (84.3, 84.25, "rounded"),  # 반올림 방식(올림, 짝수로)에 따라 84.3도 84.2도 된다
        (84.2, 84.25, "rounded"),
        (84.31, 84.25, "mismatch"),
        (84, 84.4999, "rounded"),
        (85, 84.4999, "mismatch"),
        (41_830, 41830.27419354839, "rounded"),
        (41830.0, 41830.27419354839, "mismatch"),  # 소수 첫째 자리까지 적은 값이다
        (-1.5, -1.46, "rounded"),
        (-1.5, 1.5, "mismatch"),
        (120_000_000, 120_000_001, "mismatch"),
        (1e-05, 1.04e-05, "rounded"),  # 지수로 적은 값도 적힌 자릿수로 본다
        (1e22, 1e22, "exact"),
        (1e22, 1.0000001e22, "mismatch"),  # 큰 수를 지수로 적었다고 허용 폭이 커지지 않는다
        ("가온타운", " 가온타운 ", "exact"),
        ("가온타운", "나래마을", "mismatch"),
        ("7", 7, "as_numbers"),  # 결과의 숫자를 글자로 적은 답은 따로 센다(v0.3 채점 규칙 5)
        ("2024-07-01", "2024-07-01", "exact"),
        (None, None, "exact"),
        (None, 0, "mismatch"),
        (True, True, "exact"),
        (True, 1, "mismatch"),
        (0, False, "mismatch"),
    ],
)
def test_value_against_the_result_of_its_sql(value: Any, source: Any, expected: str) -> None:
    assert grounded(((value,),), table((source,))) == expected


def test_every_answer_column_needs_a_source_column() -> None:
    source = table((1, "가", 84.25), (2, "나", 59.96))
    assert grounded((("가", 1), ("나", 2)), source) == "exact"  # 결과의 열을 다 적지 않아도, 순서를 바꿔도 된다
    assert grounded((("가", 84.3), ("나", 60.0)), source) == "rounded"  # 한 열이라도 반올림했으면 그렇게 센다
    assert grounded((("가", 99), ("나", 99)), source) == "mismatch"
    assert grounded((("가", 1), ("나", 3)), source) == "mismatch"  # 한 행만 달라도 그 열은 짝이 없다


def test_rows_are_compared_in_order_and_in_number() -> None:
    source = table((1,), (2,))
    assert grounded(((2,), (1,)), source) == "mismatch"
    assert grounded(((1,),), source) == "mismatch"
    assert grounded(((1,), (2,), (3,)), source) == "mismatch"


def test_result_that_cannot_be_the_source() -> None:
    assert grounded(((1,),), None) == "mismatch"
    assert grounded(((1,),), SqlResult(query=SQL, error="가짜 오류")) == "mismatch"
    assert grounded(((1,),), table((1,), truncated=True)) == "mismatch"  # 50행에서 잘린 결과다


def test_empty_answer_from_an_empty_result() -> None:
    assert grounded((), table()) == "exact"
    assert grounded((), table((1,))) == "mismatch"
    assert grounded((), SqlResult(query=SQL, error="가짜 오류")) == "mismatch"  # 행이 없는 것은 같지만 결과가 아니다
