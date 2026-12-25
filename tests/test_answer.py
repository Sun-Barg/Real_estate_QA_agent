"""답의 모양 시험: 스키마, 읽기, 화면에 보이는 글과 코드가 붙이는 안내."""

from __future__ import annotations

import json
from typing import Any

import pytest
from fake_model import answer_json

from real_estate_qa_agent import scope
from real_estate_qa_agent.answer import (
    ANSWER_SCHEMA,
    STATUS_LABELS,
    Answer,
    AnswerFormatError,
    Status,
    footer,
    parse_answer,
    render_answer,
)

# 구조화 출력의 스키마에 쓸 수 있다고 문서(2026-12-22)가 적은 것 가운데 이 스키마가 쓰는 낱말.
ALLOWED_KEYWORDS = {"type", "properties", "required", "additionalProperties", "items", "enum"}


def walk(schema: Any):
    if isinstance(schema, dict):
        yield schema
        for value in schema.values():
            yield from walk(value)
    elif isinstance(schema, list):
        for value in schema:
            yield from walk(value)


def test_schema_follows_the_structured_output_rules() -> None:
    properties = ANSWER_SCHEMA["properties"]
    assert list(properties) == ["status", "sql", "columns", "rows", "answer_text"]
    assert ANSWER_SCHEMA["required"] == list(properties)  # 모든 속성이 필수다
    assert properties["status"]["enum"] == ["answered", "no_match", "out_of_scope"]
    assert properties["sql"]["type"] == ["string", "null"]  # 필수로 두고 null을 받는다
    for node in walk(ANSWER_SCHEMA):
        if node.get("type") == "object":
            assert node["additionalProperties"] is False
            assert set(node) <= ALLOWED_KEYWORDS
    keywords = {key for node in walk(ANSWER_SCHEMA) if "type" in node for key in node}
    assert keywords <= ALLOWED_KEYWORDS
    json.dumps(ANSWER_SCHEMA)  # JSON으로 보낼 수 있다


def test_every_status_has_a_label() -> None:
    assert set(STATUS_LABELS) == set(Status)
    assert STATUS_LABELS[Status.ANSWERED] == "답함"
    assert STATUS_LABELS[Status.NO_MATCH] == "해당 거래 없음"
    assert STATUS_LABELS[Status.OUT_OF_SCOPE] == "범위 밖"


def test_valid_answer_is_parsed() -> None:
    answer = parse_answer(
        answer_json(columns=["구", "거래 건수", "비율"], rows=[["강남구", 3, 12.5], ["중구", 0, None], ["x", True, -1]])
    )
    assert answer == Answer(
        status=Status.ANSWERED,
        sql='SELECT count(*) AS "거래 건수" FROM apt_trade_not_cancelled',
        columns=("구", "거래 건수", "비율"),
        rows=(("강남구", 3, 12.5), ("중구", 0, None), ("x", True, -1)),
        answer_text="해제된 거래를 뺀 거래는 3건입니다.",
    )


def test_out_of_scope_answer_has_no_sql_and_no_table() -> None:
    answer = parse_answer(
        answer_json(status="out_of_scope", sql=None, columns=[], rows=[], answer_text="전세는 없습니다.")
    )
    assert (answer.status, answer.sql, answer.columns, answer.rows) == (Status.OUT_OF_SCOPE, None, (), ())


def test_status_is_compared_without_regard_to_case() -> None:
    assert parse_answer(answer_json(status="No_Match", columns=[], rows=[])).status is Status.NO_MATCH


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("답: 3건", "JSON으로 읽을 수 없습니다"),
        ('{"status": "answ', "JSON으로 읽을 수 없습니다"),
        ("[1, 2]", "JSON 객체가 아닙니다"),
        (answer_json(sql=...), "없는 키: ['sql']"),
        (answer_json(note="덧붙임"), "정하지 않은 키: ['note']"),
        (answer_json(status="maybe"), "status가 정한 값이 아닙니다"),
        (answer_json(status=None), "status가 정한 값이 아닙니다"),
        (answer_json(sql=7), "sql이 글자도 null도 아닙니다"),
        (answer_json(columns="거래 건수"), "columns가 글자의 배열이 아닙니다"),
        (answer_json(columns=[1]), "columns가 글자의 배열이 아닙니다"),
        (answer_json(rows={"거래 건수": 3}), "rows가 배열이 아닙니다"),
        (answer_json(rows=[3]), "1번째 행이"),
        (answer_json(rows=[[[3]]]), "1번째 행이"),
        (answer_json(rows=[[{"n": 3}]]), "1번째 행이"),
        (answer_json(rows=[[3], [3, 4]]), "2번째 행은 2칸인데 columns는 1개"),
        (answer_json(columns=[]), "1번째 행은 1칸인데 columns는 0개"),
        (answer_json(answer_text="   "), "answer_text가 비어 있습니다"),
        (answer_json(answer_text=None), "answer_text가 비어 있습니다"),
        ('{"status": "answered", "sql": null, "columns": ["n"], "rows": [[NaN]], "answer_text": "x"}', "1번째 행이"),
        (
            '{"status": "answered", "sql": null, "columns": ["n"], "rows": [[Infinity]], "answer_text": "x"}',
            "1번째 행이",
        ),
    ],
)
def test_malformed_answers_are_refused_with_the_reason(text: str, reason: str) -> None:
    with pytest.raises(AnswerFormatError) as caught:
        parse_answer(text)
    assert reason in str(caught.value)


def test_footer_states_source_scope_and_the_notices() -> None:
    text = footer()
    for value in (scope.DATA_SOURCE, scope.REGION_LABEL, scope.FIRST_MONTH, scope.LAST_MONTH, scope.FETCHED_ON):
        assert value in text
    for notice in (
        "관계없는 개인 과제",
        "틀릴 수 있습니다",
        "원문 자료를 직접 확인",
        "법률·세무 자문이나 투자 권유가 아닙니다",
    ):
        assert notice in text


def test_rendered_answer_has_label_table_sql_and_footer() -> None:
    answer = parse_answer(answer_json(columns=["단지", "평균(만원)"], rows=[["가상|단지", 123456], ["다른단지", None]]))
    text = render_answer(answer)
    lines = text.split("\n")
    assert lines[0] == "[답함] 해제된 거래를 뺀 거래는 3건입니다."
    assert "| 단지 | 평균(만원) |" in lines
    assert "| 가상\\|단지 | 123456 |" in lines  # 값은 고치지 않고, 표를 깨는 글자만 막는다
    assert "| 다른단지 |  |" in lines
    assert lines[lines.index("답 표를 만든 SQL:") + 1] == answer.sql
    assert text.endswith(footer())


def test_rendered_answer_without_table_or_sql_still_has_the_footer() -> None:
    answer = parse_answer(
        answer_json(status="out_of_scope", sql=None, columns=[], rows=[], answer_text="전세는 없습니다.")
    )
    text = render_answer(answer)
    assert text.startswith("[범위 밖] 전세는 없습니다.")
    assert "|" not in text.split(footer())[0] and "SQL" not in text
    assert text.endswith(footer())
