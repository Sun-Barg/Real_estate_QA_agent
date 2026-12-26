"""표 비교에서 v0.3에 고친 규칙: 열의 일대일 짝짓기, 정답의 빈 값, 행의 순서를 보지 않는 문항.

값은 모두 지어낸 것이다. v0.2부터 있던 규칙(자릿수, 글자, 열 이름과 순서, 남는 열)의 시험은 test_questions.py에 있다.
반올림의 경계(v0.3 채점 규칙 6)는 코드를 그대로 두기로 한 것이라, 평가 계획에 적을 글대로 동작하는지만 여기서 본다.
"""

from __future__ import annotations

import random
from dataclasses import replace
from itertools import permutations
from pathlib import Path

import pytest
from fake_set import COUNT, MEAN, MONTH, NAME, WHOLE, make_question

from real_estate_qa_agent.errors import QuestionSetError
from real_estate_qa_agent.questions.compare import _pairs, matched_columns, same_table, same_value
from real_estate_qa_agent.questions.spec import (
    MAX_ANY_ORDER_ROWS,
    Column,
    Kind,
    Question,
    RowOrder,
    dump_questions,
    load_questions,
)

# 정답의 빈 값(v0.3 채점 규칙 2)


@pytest.mark.parametrize(
    ("column", "gold", "value", "same"),
    [
        (COUNT, None, None, True),
        (MEAN, None, None, True),
        (NAME, None, None, True),
        # 정답이 빈 값이면 0도, 빈 글자도, 'null'이라는 글자도 같지 않다.
        (COUNT, None, 0, False),
        (MEAN, None, 0.0, False),
        (MEAN, None, "", False),
        (NAME, None, "", False),
        (NAME, None, "None", False),
        (NAME, None, "null", False),
        (COUNT, None, False, False),
        # 답의 null은 정답의 빈 값과만 같다.
        (COUNT, 0, None, False),
        (MEAN, 0.0, None, False),
        (NAME, "", None, False),
        (NAME, "None", None, False),
    ],
)
def test_empty_value_only_equals_null(column: Column, gold: object, value: object, same: bool) -> None:
    assert same_value(column, gold, value) is same


def test_table_with_empty_values() -> None:
    """거래가 없는 달의 평균처럼 정답에 빈 값이 든 표. 전에는 숫자 열의 빈 값에서 예외가 났다."""
    columns, gold = (MONTH, COUNT, MEAN), ((1, 3, 84.25), (2, 0, None), (3, 5, 59.96))
    assert same_table(columns, gold, [(1, 3, 84.3), (2, 0, None), (3, 5, 60.0)])
    assert not same_table(columns, gold, [(1, 3, 84.3), (2, 0, 0), (3, 5, 60.0)])  # 빈 값을 0으로 적음
    assert not same_table(columns, gold, [(1, 3, 84.3), (2, 0, "-"), (3, 5, 60.0)])
    assert not same_table(columns, gold, [(1, 3, 84.3), (2, None, None), (3, 5, 60.0)])  # 건수 0을 비움
    assert not same_table(columns, gold, [(1, 3, None), (2, 0, None), (3, 5, None)])  # 값이 있는 칸도 비움


# 반올림의 경계(v0.3 채점 규칙 6): 차이가 질문이 정한 자릿수의 마지막 자리 반 단위 이하이면 맞다


@pytest.mark.parametrize(
    ("column", "gold", "value", "same"),
    [
        # 정답이 경계에 정확히 걸리면 올린 값과 내린 값을 모두 받는다.
        (MEAN, 12.25, 12.3, True),
        (MEAN, 12.25, 12.2, True),
        (MEAN, 12.25, 12.31, False),
        (MEAN, 12.25, 12.19, False),
        (MEAN, 12.25, 12.4, False),
        (MEAN, 12.25, 12.1, False),
        (WHOLE, 41830.5, 41830, True),
        (WHOLE, 41830.5, 41831, True),
        (WHOLE, 41830.5, 41832, False),
        (WHOLE, 41830.5, 41829, False),
        (Column("비율", Kind.REAL, 2), 0.125, 0.12, True),
        (Column("비율", Kind.REAL, 2), 0.125, 0.13, True),
        (Column("비율", Kind.REAL, 2), 0.125, 0.14, False),
        # 경계에 걸리지 않은 정답은 반올림한 값 하나만 받는다(적는 자릿수를 지킨 답에서).
        (MEAN, 12.27, 12.3, True),
        (MEAN, 12.27, 12.2, False),
        (WHOLE, 41830.27, 41830, True),
        (WHOLE, 41830.27, 41831, False),
        # 물은 자릿수보다 길게 적은 답은 반올림하지 않고 적힌 값 그대로 견준다.
        (MEAN, 12.27, 12.27, True),
        (MEAN, 12.27, 12.32, True),
        (MEAN, 12.27, 12.33, False),
        (MEAN, 12.27, 12.22, True),
        (MEAN, 12.27, 12.21, False),
        (WHOLE, 41830.27, 41830.77, True),
        (WHOLE, 41830.27, 41830.78, False),
        # 정수는 정확히 같아야 한다. 소수로 적었어도 값이 같으면 같다.
        (COUNT, 7, 7, True),
        (COUNT, 7, 7.0, True),
        (COUNT, 7, 7.4, False),
        (COUNT, 7, 8, False),
    ],
)
def test_real_numbers_within_half_a_unit(column: Column, gold: object, value: object, same: bool) -> None:
    assert same_value(column, gold, value) is same


# 열의 일대일 짝짓기(v0.3 채점 규칙 1)


def test_one_answer_column_is_paired_with_one_gold_column() -> None:
    """값이 같은 두 열을 묻는 문항. 전에는 한 열만 적은 답과, 둘째 열이 틀린 답이 맞다고 채점됐다."""
    columns, gold = (COUNT, COUNT), ((120, 120),)
    assert same_table(columns, gold, [(120, 120)])
    assert not same_table(columns, gold, [(120,)])
    assert not same_table(columns, gold, [(120, 999)])
    assert matched_columns(columns, gold, [(120, 999)]) == (1, None)
    assert matched_columns(columns, gold, [(120, 5, 120)]) == (1, 3)


def test_pairing_looks_past_the_first_fit() -> None:
    """앞의 정답 열이 맞는 첫 열을 그냥 집으면 뒤의 정답 열이 짝을 잃는 표. 짝이 있으면 찾아야 한다."""
    # 정수로 물은 평균 5.4에는 5와 5.4가 모두 맞고, 건수 5에는 5만 맞는다.
    columns, gold = (WHOLE, COUNT), ((5.4, 5),)
    assert matched_columns(columns, gold, [(5, 5.4)]) == (2, 1)
    assert same_table(columns, gold, [(5, 5.4)])
    assert same_table(columns, gold, [(5.4, 5)])
    assert not same_table(columns, gold, [(5.4, 5.4)])  # 건수 5와 맞는 열이 없다


def test_pairing_prefers_the_earliest_columns() -> None:
    columns, gold = (COUNT, COUNT), ((7, 7), (9, 9))
    assert matched_columns(columns, gold, [(7, 7, 7), (9, 9, 9)]) == (1, 2)
    assert matched_columns(columns, gold, [(0, 7, 7), (0, 9, 9)]) == (2, 3)
    # 짝이 하나뿐이면 앞의 정답 열이 갖는다.
    assert matched_columns(columns, gold, [(0, 7), (0, 9)]) == (2, None)


def test_pairing_skips_labels_and_needs_the_same_number_of_rows() -> None:
    columns, gold = (MONTH, COUNT, NAME), ((1, 30, "가온"), (2, 45, "나래"))
    assert matched_columns(columns, gold, [("가온", 30), ("나래", 45)]) == (2, 1)
    assert matched_columns(columns, gold, [("가온", 30)]) == (None, None)
    assert matched_columns(columns, gold, []) == (None, None)
    # 칸 수가 다른 행이 섞여 있으면 모든 행에 있는 열까지만 본다.
    assert matched_columns(columns, gold, [(30, "가온"), (45,)]) == (1, None)


def _brute_force(fits: list[frozenset[int]]) -> tuple[int | None, ...]:
    """모든 짝짓기를 늘어놓고 고른다: 짝이 가장 많은 것, 그 가운데 앞의 정답 열부터 가장 앞의 답 열을 쓰는 것."""
    width = max((j for fit in fits for j in fit), default=-1) + 1
    slots: list[int | None] = [*range(width), *[None] * len(fits)]
    found = {
        choice
        for choice in permutations(slots, len(fits))
        if all(j is None or j in fit for j, fit in zip(choice, fits, strict=True))
    }
    return min(found, key=lambda choice: (sum(j is None for j in choice), [width if j is None else j for j in choice]))


def test_pairing_agrees_with_brute_force() -> None:
    dice = random.Random(20261225)
    for _ in range(400):
        gold_columns, answer_columns = dice.randint(0, 4), dice.randint(0, 5)
        fits = [frozenset(j for j in range(answer_columns) if dice.random() < 0.45) for _ in range(gold_columns)]
        assert _pairs(fits) == _brute_force(fits), fits


# 행의 순서를 보지 않는 문항


def test_rows_in_any_order() -> None:
    columns, gold = (NAME, COUNT), (("가온구", 12), ("나래구", 7), ("다솜구", 7))
    swapped = [("다솜구", 7), ("가온구", 12), ("나래구", 7)]
    assert not same_table(columns, gold, swapped)
    assert same_table(columns, gold, swapped, any_order=True)
    assert same_table(columns, gold, gold, any_order=True)
    # 열의 순서와 남는 열은 여기서도 보지 않는다.
    assert same_table(columns, gold, [(7, "다솜구", 0.5), (12, "가온구", 0.1), (7, "나래구", 0.2)], any_order=True)
    assert matched_columns(columns, gold, [(7, "다솜구"), (12, "가온구"), (7, "나래구")], any_order=True) == (2, 1)


def test_rows_in_any_order_still_need_the_right_rows() -> None:
    columns, gold = (NAME, COUNT), (("가온구", 12), ("나래구", 7))
    assert not same_table(columns, gold, [("나래구", 12), ("가온구", 7)], any_order=True)  # 값이 다른 행에 붙음
    assert not same_table(columns, gold, [("나래구", 7)], any_order=True)
    assert not same_table(columns, gold, [("나래구", 7), ("가온구", 12), ("다솜구", 1)], any_order=True)
    assert not same_table(columns, gold, [("나래구", 7), ("나래구", 7)], any_order=True)
    # 맞는 순서가 없으면 적힌 순서대로 견준 짝을 알려 준다.
    assert matched_columns(columns, gold, [("나래구", 12), ("가온구", 7)], any_order=True) == (None, 2)
    assert matched_columns(columns, gold, [("가온구", 7), ("나래구", 12)], any_order=True) == (1, None)


def test_rows_in_any_order_are_limited() -> None:
    columns = (COUNT,)
    most = tuple((n,) for n in range(MAX_ANY_ORDER_ROWS))
    assert same_table(columns, most, tuple(reversed(most)), any_order=True)
    more = tuple((n,) for n in range(MAX_ANY_ORDER_ROWS + 1))
    with pytest.raises(ValueError, match="행까지만"):
        same_table(columns, more, more, any_order=True)
    # 행 수가 다르면 순서를 늘어놓기 전에 틀린 답이다.
    assert not same_table(columns, most, more, any_order=True)


def test_row_order_in_the_question_file(tmp_path: Path) -> None:
    given = make_question("A01", (NAME, COUNT), (("가온구", 12), ("나래구", 7)))
    free = replace(given, id="A02", row_order=RowOrder.ANY)
    assert not given.any_order and free.any_order
    # 순서대로 견주는 문항에는 키를 적지 않는다. 이 키가 없던 때에 굳힌 문항 파일이 그대로 다시 나온다.
    assert "row_order" not in given.to_json()
    assert '"row_order": "any"' in free.to_json()
    path = tmp_path / "questions.jsonl"
    dump_questions(path, [given, free])
    assert load_questions(path) == [given, free]


def test_row_order_is_checked_when_loading(tmp_path: Path) -> None:
    most = make_question("A01", (COUNT,), tuple((n,) for n in range(MAX_ANY_ORDER_ROWS)))
    assert replace(most, row_order=RowOrder.ANY).any_order  # 상한과 같은 행 수까지는 된다
    question = make_question("A01", (COUNT,), tuple((n,) for n in range(MAX_ANY_ORDER_ROWS + 1)))
    with pytest.raises(ValueError, match="행 이하"):
        replace(question, row_order=RowOrder.ANY)
    path = tmp_path / "questions.jsonl"
    path.write_text(question.to_json()[:-1] + ', "row_order": "any"}\n', encoding="utf-8")
    with pytest.raises(QuestionSetError, match="1번째 줄"):
        load_questions(path)
    path.write_text(make_question("A01").to_json()[:-1] + ', "row_order": "sorted"}\n', encoding="utf-8")
    with pytest.raises(QuestionSetError, match="1번째 줄"):
        load_questions(path)


def test_question_keeps_its_old_shape() -> None:
    """row_order를 적지 않고 만든 문항은 순서대로 견준다(v0.2의 문항 파일)."""
    question = make_question("A01")
    assert question.row_order is RowOrder.GIVEN
    assert Question.from_json(question.to_json()) == question
