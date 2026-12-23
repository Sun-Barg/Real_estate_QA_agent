"""요약 시험: 표의 숫자가 기록에서 따로 센 값과 같은지, 통과 기준의 경계, 올려도 되는 것만 담는지.

기록은 파일로 읽었을 때의 모양(JSON)으로 지어낸다. 답에 적힌 SQL을 다시 돌리는 자리에는 가짜를 끼운다.
"""

from __future__ import annotations

import json
import random
import re
from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import Decimal
from statistics import median
from typing import Any

import pytest
from fake_set import make_question, small_set

from real_estate_qa_agent.answer import Status
from real_estate_qa_agent.evaluate.runner import make_jobs
from real_estate_qa_agent.evaluate.summary import (
    PASS_BROKEN,
    PASS_CORRECT,
    PASS_REPEATS,
    PASS_STATUS,
    Graded,
    build_summary,
    grade_all,
    grade_line,
    pass_rows,
)
from real_estate_qa_agent.questions.spec import Question
from real_estate_qa_agent.sqltool import SqlResult

NOW = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)  # 요약에는 한국 시간(21시)으로 적힌다
CONDITIONS = {
    "same": {
        "set": "dev",
        "question_ids": ["A01"],
        "repeats": 1,
        "questions_sha256": "f" * 64,
        "prompt_version": 1,
        "prompt_sha256": "e" * 64,
        "model": "claude-opus-5-6",
        "effort": "medium",
        "max_tokens": 8192,
        "sql_limits": {"statement_timeout_ms": 5000, "max_rows": 50, "max_calls": 6},
        "packages": {"python": "3.13.1", "langgraph": "1.3.5"},
        "postgresql": "18.7",
    },
    "noted": {},
}


def record_of(
    question: Question,
    repeat: int = 1,
    *,
    rows: Sequence[Sequence[Any]] | None = None,
    status: str = "answered",
    outcome: str = "answer",
    sql: str | None = "SELECT 답",
    cost: float = 0.02,
    elapsed: float = 10.0,
    attempt: int = 1,
    halt: dict[str, Any] | None = None,
    reads: tuple[int, int] = (0, 0),
    minute: int = 0,
) -> dict[str, Any]:
    """모델을 두 번 부른 실행 하나의 기록. rows를 주지 않으면 정답을 낸다. reads는 요청마다 캐시에서 읽은 토큰이다."""
    rows = question.rows if rows is None else rows
    answer = {
        "status": status,
        "sql": sql,
        "columns": [f"열 {n}" for n in range(len(rows[0]))] if rows else [],
        "rows": [list(row) for row in rows],
        "answer_text": "비밀 답 글",
    }
    usage = {"input_tokens": 100, "output_tokens": 50, "cache_creation_input_tokens": 10}
    call = {"elapsed_s": 1.0, "cost_usd": cost / 2, "model": "claude-opus-5-6", "stop_reason": "x", "error": None}
    record = {
        "commit": "c" * 40,
        "uncommitted": False,
        "question_id": question.id,
        "repeat": repeat,
        "attempt": attempt,
        "halt": halt,
        "started_at": f"2026-12-22T20:{minute:02d}:00+09:00",
        "elapsed_s": elapsed,
        "question": question.question,
        "outcome": outcome,
        "detail": "" if outcome == "answer" else "가짜 설명",
        "answer": answer if outcome == "answer" else None,
        "cost_usd": cost,
        "calls": [{**call, "usage": {**usage, "cache_read_input_tokens": read}} for read in reads],
        "sql": [{"query": "SELECT 도구", "rows": [["비밀 거래 행"]]}],
    }
    return json.loads(json.dumps(record))


def rerun(query: str) -> SqlResult:
    return SqlResult(query=query, columns=("n",), rows=((-1,),))


def graded_of(questions: Sequence[Question], repeats: int, records: list[dict[str, Any]]) -> list[Graded]:
    return grade_all(make_jobs(questions, repeats), records, rerun)


def summary_of(
    questions: Sequence[Question], records: list[dict[str, Any]], *, set_name: str = "dev", repeats: int = 1
) -> str:
    same = CONDITIONS["same"] | {"set": set_name, "repeats": repeats, "question_ids": [q.id for q in questions]}
    jobs = make_jobs(questions, repeats)
    return build_summary(
        "이름",
        {"same": same, "noted": {}},
        jobs,
        records,
        grade_all(jobs, records, rerun),
        spent_total=Decimal("4.5"),
        total_limit=Decimal(30),
        now=NOW,
    )


def cells(text: str, first: str) -> list[str]:
    """첫 칸이 first인 표의 줄에서 나머지 칸."""
    for line in text.splitlines():
        parts = [part.strip() for part in line.strip("|").split("|")]
        if line.startswith("|") and parts[0] == first:
            return parts[1:]
    raise AssertionError(f"표에 {first!r} 줄이 없습니다")


# ---- 채점할 기록 고르기


def test_last_try_is_graded_and_missing_runs_are_left_out() -> None:
    a, b, c = (make_question(i) for i in ("A01", "A02", "B01"))
    records = [
        record_of(a, outcome="error"),
        record_of(b, rows=[[8]], halt={"why": "가짜", "voids": 1}),  # 시도로 세지 않는다
        record_of(a, attempt=2),
    ]
    graded = graded_of([a, b, c], 1, records)
    assert [(item.question.id, item.record["attempt"], item.grade.correct) for item in graded] == [("A01", 2, True)]


# ---- 표의 숫자


def test_numbers_match_a_separate_count_of_the_records() -> None:
    """난수로 만든 기록에서 표의 숫자를 기록만 보고 다시 센다."""
    rng = random.Random(5)
    questions = [make_question(f"{letter}{n:02d}") for letter in "ABD" for n in range(1, 6)]
    questions += [make_question(f"F{n:02d}", (), (), sql=None, status=Status.OUT_OF_SCOPE) for n in range(1, 4)]
    records = []
    for repeat in (1, 2, 3):
        for question in questions:
            right = "answered" if question.rows else "out_of_scope"
            kind = rng.choice(("맞음", "맞음", "맞음", "값", "status", "truncated", "error", "call_limit"))
            changes: dict[str, Any] = {"status": right, "cost": rng.randint(1, 900) / 10_000}
            if kind == "값":
                changes |= {"rows": [[999]]} if question.rows else {"status": "answered"}
            elif kind == "status":
                changes["status"] = "no_match"
            elif kind != "맞음":
                changes["outcome"] = kind
            records.append(record_of(question, repeat, **changes) | {"kind": kind})
    text = summary_of(questions, records, repeats=3)

    def count(letters: str, *kinds: str) -> int:
        return sum(r["question_id"][0] in letters and (not kinds or r["kind"] in kinds) for r in records)

    for letters, label in (
        ("A", "A. 단순 집계"),
        ("B", "B. 조건 조합"),
        ("ABD", "**앞 다섯 범주 합**"),
        ("F", "**F. 답하면 안 되거나 자료가 없는 질문**(status만)"),
    ):
        right, errors = count(letters, "맞음"), count(letters, "error")
        whole = count(letters) - errors
        assert cells(text, label) == [str(right), str(whole), f"{100 * right / whole:.1f}%", str(errors)]
    # 여섯째 범주는 합 아래에 한 번만 나온다.
    table = text.split("## 정답률")[1].split("## ")[0]
    assert re.findall(r"^\| \**([ABDF앞])", table, re.MULTILINE) == ["A", "B", "D", "앞", "F"]
    assert cells(text, "오류") == [str(count("ABDF", "error"))]
    assert cells(text, "잘림") == [str(count("ABDF", "truncated"))]
    assert cells(text, "호출 한도 초과") == [str(count("ABDF", "call_limit"))]
    assert cells(text, "범위 판단 틀림") == [str(count("ABDF", "status") + count("F", "값"))]
    assert cells(text, "SQL 결과 틀림") == [str(count("ABD", "값"))]
    for wins in range(4):
        ids = [q.id for q in questions]
        won = [sum(r["question_id"] == i and r["kind"] == "맞음" for r in records) for i in ids]
        assert cells(text, f"3번 가운데 {wins}번 맞음") == [str(won.count(wins))]
    counted = [r["cost_usd"] for r in records if r["kind"] != "error"]
    four = (sum(counted), sum(counted) / len(counted), median(counted), max(counted))
    assert cells(text, "비용(달러)") == [f"{value:.4f}" for value in four]
    assert f"이 실행에 쓴 돈은 모두 {sum(r['cost_usd'] for r in records):.4f}달러입니다" in text
    assert cells(text, "출력 토큰")[0] == f"{100 * len(counted):,}"  # 요청 둘에 50씩이다


def test_standard_error_counts_questions_not_runs() -> None:
    """50문항을 세 번씩 돌려 80%면 √(0.8×0.2/50) = 5.7%포인트다. 150으로 나누지 않는다(결정 8)."""
    questions = [make_question(f"A{n:02d}") for n in range(1, 51)]
    records = [
        record_of(question, repeat, rows=[[7 if n < 40 else 8]])
        for repeat in (1, 2, 3)
        for n, question in enumerate(questions)
    ]
    assert "앞 다섯 범주 5.7%포인트(50문항), 여섯째 범주 -입니다" in summary_of(questions, records, repeats=3)


def test_grounding_is_counted_among_answered_only() -> None:
    questions = [make_question(i) for i in ("A01", "A02", "B01", "D01")]
    records = [
        record_of(questions[0], rows=[[-1]]),
        record_of(questions[1], rows=[[-1]]),
        record_of(questions[2]),
        record_of(questions[3], status="no_match"),
    ]
    text = summary_of(questions, records)
    assert cells(text, "그대로 같음") == ["2", "66.7%"]  # 다시 돌린 결과는 언제나 -1이다(rerun)
    assert cells(text, "반올림하면 같음") == ["0", "0.0%"]
    assert cells(text, "다름") == ["1", "33.3%"]


def test_each_question_has_its_own_line() -> None:
    a, b = make_question("A01"), make_question("B01")
    records = [
        record_of(a, 1, cost=0.01),
        record_of(b, 1, cost=0.02, rows=[[8, 1]]),
        record_of(a, 2, cost=0.03, outcome="truncated"),
    ]
    text = summary_of([a, b], records, repeats=2)
    assert cells(text, "A01") == ["맞음 (근거 다름)", "잘림", "0.0400"]
    assert cells(text, "B01") == ["SQL 결과 틀림 (근거 다름, 남는 열 2)", "아직", "0.0200"]
    assert "**아직 1번이 남은 실행입니다." in text


def test_questions_that_failed_once_are_still_to_be_run() -> None:
    a, b = make_question("A01"), make_question("A02")
    records = [record_of(a, outcome="error"), record_of(b)]
    text = summary_of([a, b], records)
    assert "**아직 1번이 남은 실행입니다." in text
    assert "한 번 다시 돌린 실행은 0번, 아직 다시 돌리지 않은 실행은 1번입니다." in text
    text = summary_of([a, b], [*records, record_of(a, attempt=2)])
    assert "모두 끝난 실행입니다." in text
    assert "한 번 다시 돌린 실행은 1번, 아직 다시 돌리지 않은 실행은 0번입니다." in text
    assert "회차마다 갈린 정도" not in text  # 한 번만 돌렸으면 견줄 회차가 없다


def test_conditions_are_written_at_the_top() -> None:
    question = make_question("A01")
    records = [
        # 시도로 세지 않은 기록이다. 아래 표의 숫자가 나온 기록이 아니므로 때와 커밋을 적지 않는다.
        record_of(question, minute=1, halt={"why": "가짜", "voids": 1}) | {"commit": "e" * 40},
        record_of(question, minute=5),
        record_of(question, 2, minute=9) | {"commit": "d" * 40, "uncommitted": True},
    ]
    text = summary_of([question], records, repeats=2)
    for line in (
        "- 만든 때: 2026-12-22 21:00 (한국 시간)",
        "- 만든 명령: `python -m real_estate_qa_agent.evaluate grade 이름`",
        "- 세트: dev, 1문항 × 2회 = 2번 (문항 파일의 해시 ffffffffffff)",
        "- 문항을 시작한 때: 처음 2026-12-22 20:05, 마지막 2026-12-22 20:09",
        "- 모델: claude-opus-5-6, effort medium, max_tokens 8,192",
        "- 시스템 프롬프트: 판 1 (해시 eeeeeeeeeeee)",
        "- SQL 도구의 제한: 5초, 50행, 질문 하나에 6번",
        "- 데이터: 서울 25개 구, 계약월 2020-01 ~ 2026-10, 2026-12-19에 받음",
        f"- 커밋: {'c' * 40}, {'d' * 40}(커밋하지 않은 변경 있음)",
        "- 판: python 3.13.1, langgraph 1.3.5, PostgreSQL 18.7",
        "모두 끝난 실행입니다.",
    ):
        assert line in text.splitlines()


def test_spending_that_did_not_become_a_grade_is_still_shown() -> None:
    a, b = make_question("A01"), make_question("A02")
    halted = record_of(b, cost=0.5, halt={"why": "모델 키가 맞지 않습니다(401)", "voids": 1})
    done = [record_of(a, cost=0.02, reads=(100, 100)), record_of(b, cost=0.04, reads=(0, 100))]
    text = summary_of([a, b], [done[0], halted, done[1]])
    assert cells(text, "비용(달러)") == ["0.0600", "0.0300", "0.0300", "0.0400"]  # 합, 평균, 중앙값, 최대
    assert "이 실행에 쓴 돈은 모두 0.5600달러입니다" in text
    assert "실행 전체를 멈춘 일이 1번 있었습니다." in text and "- 모델 키가 맞지 않습니다(401)" in text
    assert "첫 요청에서 이미 캐시를 읽은 실행은 2개 가운데 1개입니다" in text


def test_run_that_stopped_before_any_try_tells_why() -> None:
    """키나 결제의 오류, 다른 모델의 응답이면 첫 문항에서 멈추고 그 기록은 시도로 세지 않는다."""
    a, b = make_question("A01"), make_question("A02")
    whys = ("모델 키가 맞지 않습니다(401): 가짜", "크레딧 잔액이 모자랍니다: 가짜")
    records = [
        record_of(a, cost=cost, minute=minute, halt={"why": why, "voids": 1})
        for why, cost, minute in zip(whys, (0.02, 0.0), (9, 5), strict=True)
    ]
    records[1]["commit"] = "d" * 40
    text = summary_of([a, b], records)
    for line in (
        "- 문항을 시작한 때: 처음 2026-12-22 20:05, 마지막 2026-12-22 20:09",
        f"- 커밋: {'c' * 40}, {'d' * 40}",
        "**채점한 실행이 없습니다. 기록 2줄은 모두 실행을 멈춘 일에 걸려 시도로 세지 않습니다.**",
        "실행 전체를 멈춘 일이 2번 있었습니다.",
        *(f"- {why}" for why in whys),
    ):
        assert line in text.splitlines()
    assert "이 실행에 쓴 돈은 모두 0.0200달러입니다" in text
    assert "## " not in text  # 빈 표는 만들지 않는다


def test_estimate_is_the_mean_times_the_number_of_runs() -> None:
    """가운데 값이 아니라 평균을 곱한다. 비싼 문항 몇 개가 전체 비용을 정하기 때문이다. 오류로 끝난 것은 뺀다."""
    questions = [make_question(i) for i in ("A01", "A02", "A03", "A04")]
    costs = ((0.01, 10), (0.02, 20), (0.06, 60))
    records = [record_of(q, cost=cost, elapsed=s) for q, (cost, s) in zip(questions, costs, strict=False)]
    records.append(record_of(questions[3], outcome="error", cost=9))
    text = summary_of(questions, records)
    assert "- dev 24문항 한 번: 0.0300달러 × 24 = 0.72달러, 30.0초 × 24 = 12분" in text
    assert "- 시험 60문항 세 번: 0.0300달러 × 180 = 5.40달러, 30.0초 × 180 = 90분" in text
    assert "v0.2에 지금까지 쓴 돈은 4.50달러이고 상한은 30달러입니다." in text
    assert "비용 어림" not in summary_of(questions, records, set_name="test")


# ---- 통과 기준


def test_decided_pass_marks() -> None:
    """결정 8. 결과를 본 뒤에는 고치지 않는다."""
    assert (PASS_REPEATS, PASS_CORRECT, PASS_STATUS, PASS_BROKEN) == (3, 0.80, 0.80, 0.05)


FIRST_FIVE = [make_question(f"A{n:02d}") for n in range(1, 51)]
SIXTH = [make_question(f"F{n:02d}", (), (), sql=None, status=Status.OUT_OF_SCOPE) for n in range(1, 11)]


def full_test(
    wrong: int = 0, wrong_status: int = 0, broken: Sequence[str] = (), errors: int = 0
) -> list[dict[str, Any]]:
    """시험 180번의 기록. 앞 다섯 범주에서 앞에서부터 broken, errors, wrong 순서로 틀리게 한다."""
    plan: list[dict[str, Any]] = [{"outcome": kind} for kind in broken]
    plan += [{"outcome": "error"}] * errors + [{"rows": [[8]]}] * wrong
    runs = [(question, repeat) for repeat in (1, 2, 3) for question in FIRST_FIVE]
    records = [record_of(q, r, **(plan[n] if n < len(plan) else {})) for n, (q, r) in enumerate(runs)]
    status = [(question, repeat) for repeat in (1, 2, 3) for question in SIXTH]
    return records + [
        record_of(q, r, status="no_match" if n < wrong_status else "out_of_scope") for n, (q, r) in enumerate(status)
    ]


def verdicts(records: list[dict[str, Any]]) -> list[tuple[str, str]]:
    return [(row[2], row[3]) for row in pass_rows(graded_of([*FIRST_FIVE, *SIXTH], 3, records))]


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({}, [("150/150 (100.0%)", "통과"), ("30/30 (100.0%)", "통과"), ("0/180 (0.0%)", "통과")]),
        ({"wrong": 30}, [("120/150 (80.0%)", "통과"), ("30/30 (100.0%)", "통과"), ("0/180 (0.0%)", "통과")]),
        ({"wrong": 31}, [("119/150 (79.3%)", "못 미침"), ("30/30 (100.0%)", "통과"), ("0/180 (0.0%)", "통과")]),
        ({"wrong_status": 6}, [("150/150 (100.0%)", "통과"), ("24/30 (80.0%)", "통과"), ("0/180 (0.0%)", "통과")]),
        ({"wrong_status": 7}, [("150/150 (100.0%)", "통과"), ("23/30 (76.7%)", "못 미침"), ("0/180 (0.0%)", "통과")]),
        (
            {"broken": ["truncated", "bad_format", "schema_failed", "other_stop", "call_limit"] + ["truncated"] * 4},
            [("141/150 (94.0%)", "통과"), ("30/30 (100.0%)", "통과"), ("9/180 (5.0%)", "통과")],
        ),
        (
            {"broken": ["truncated"] * 10},
            [("140/150 (93.3%)", "통과"), ("30/30 (100.0%)", "통과"), ("10/180 (5.6%)", "못 미침")],
        ),
        # 거절은 틀린 답이지만 ③의 합에는 들지 않는다. 다시 돌려도 오류인 것은 분모에서 빠진다.
        (
            {"broken": ["refusal"] * 10, "errors": 10},
            [("130/140 (92.9%)", "통과"), ("30/30 (100.0%)", "통과"), ("0/170 (0.0%)", "통과")],
        ),
    ],
)
def test_pass_marks_at_their_edges(changes: dict[str, Any], expected: list[tuple[str, str]]) -> None:
    assert verdicts(full_test(**changes)) == expected


def test_nothing_to_grade_is_not_a_pass() -> None:
    assert [row[3] for row in pass_rows([])] == ["채점한 것이 없음"] * 3


def test_verdict_comes_only_after_the_whole_test_set() -> None:
    questions, records = [*FIRST_FIVE, *SIXTH], full_test()
    assert cells(summary_of(questions, records, set_name="test", repeats=3), "① 앞 다섯 범주의 정답률")[2] == "통과"
    later = "시험 세트를 3회 모두 돌린 뒤에 판정합니다."
    assert later in summary_of(questions, records[:-1], set_name="test", repeats=3)
    once = [record for record in records if record["repeat"] == 1]
    assert later in summary_of(questions, once, set_name="test", repeats=1)
    assert "통과 기준" not in summary_of(questions, records, set_name="dev", repeats=3)


# ---- 올려도 되는 것만


def test_results_leave_out_the_question_the_gold_and_the_deals() -> None:
    questions = small_set()
    records = [
        record_of(q, status=q.status.value, rows=[] if q.status is not Status.ANSWERED else None) for q in questions
    ]
    lines = "\n".join(json.dumps(grade_line(item), ensure_ascii=False) for item in graded_of(questions, 1, records))
    text = summary_of(questions, records)
    for secret in ("질문 글", "비밀 거래 행", "비밀 답 글"):
        assert secret not in lines + text
    # 요약에는 답도 없다. 실행마다의 줄에는 모델이 쓴 SQL과 답의 표가 있다(결정 11).
    assert "가온타운" not in text and "SELECT" not in text
    first = json.loads(lines.splitlines()[0])
    assert first == {
        "question_id": "A01",
        "category": "단순 집계",
        "repeat": 1,
        "attempt": 1,
        "correct": True,
        "failure": None,
        "matched": [1],
        "extra_columns": 0,
        "grounding": "mismatch",
        "outcome": "answer",
        "detail": "",
        "models": ["claude-opus-5-6"],
        "model_calls": 2,
        "sql_calls": 1,
        "tokens": {"input": 200, "cache_write": 20, "cache_read": 0, "output": 100},
        "cost_usd": 0.02,
        "elapsed_s": 10.0,
        "queries": ["SELECT 도구"],
        "answer": {"status": "answered", "sql": "SELECT 답", "columns": ["열 0"], "rows": [[1234]]},
    }


def test_models_that_answered_are_named_without_the_failed_requests() -> None:
    question = make_question("A01")
    record = record_of(question)
    record["calls"].append({**record["calls"][0], "model": None, "usage": None, "error": {"name": "가짜"}})
    (item,) = graded_of([question], 1, [record])
    assert grade_line(item)["models"] == ["claude-opus-5-6"] and grade_line(item)["model_calls"] == 3


def test_no_line_in_the_summary_is_a_bare_number_without_a_label() -> None:
    """표의 줄마다 칸 수가 머리와 같다(줄이 밀린 표는 숫자를 엉뚱한 칸에 보인다)."""
    text = summary_of(small_set(), [record_of(q, status=q.status.value) for q in small_set()], repeats=2)
    width = None
    for line in text.splitlines():
        if not line.startswith("|"):
            width = None
            continue
        found = len(re.findall(r"(?<!\\)\|", line))
        width = width or found
        assert found == width, line
