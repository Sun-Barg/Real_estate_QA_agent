"""실행 기록 시험: 쓴 것을 그대로 다시 읽는지, 쓴 돈을 맞게 더하는지, 상한에서 멈추는지."""

from __future__ import annotations

import json
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fake_model import FAKE_MODEL_NAME, FakeSqlTool, ScriptedModel, ai_answer, ai_empty, ai_sql, fake_usage
from fakes import FAKE_KEY, FAKE_MODEL_KEY, FAKE_QUOTED_SECRET

from real_estate_qa_agent.errors import EvaluateError
from real_estate_qa_agent.graph import Agent, AgentRun
from real_estate_qa_agent.meter import Meter
from real_estate_qa_agent.model import DEFAULT_MODEL
from real_estate_qa_agent.records import (
    RESERVE_USD,
    TOTAL_LIMIT_USD,
    TOTAL_NAME,
    append_record,
    budget_refusal,
    make_record,
    read_records,
    spent_in,
    spent_usd,
)
from real_estate_qa_agent.report import KST
from real_estate_qa_agent.sqltool import SqlResult

QUESTION = "2024년 7월 종로구 거래는 몇 건인가요?"
STARTED = datetime(2026, 12, 22, 9, 30, 5, 123456, tzinfo=KST)


def record_of(run: AgentRun | None, meter: Meter) -> dict[str, Any]:
    return make_record(
        QUESTION, run, meter.calls, started_at=STARTED, elapsed_s=3.14159, prompt_version=1, prompt_sha256="abc"
    )


def asked() -> tuple[AgentRun, Meter]:
    """SQL 하나를 돌리고 답한 실행."""
    meter = Meter(
        ScriptedModel([ai_sql("SELECT 7", usage=fake_usage(100, 20, written=3_000)), ai_answer()]), DEFAULT_MODEL
    )
    result = SqlResult(query="SELECT 7", columns=("n", "이름"), rows=((7, None), (8, "가")), elapsed_s=0.12345)
    return Agent(meter, FakeSqlTool(results=[result])).ask(QUESTION), meter


def test_decided_limits() -> None:
    """v0.4 결정 9의 상한(v0.2의 30달러, v0.3의 80달러와 따로 센다)과 2026-12-22에 정한 것 3의 남겨 둘 돈.

    바꾸면 실행 조건이 바뀌므로 여기에도 적어 둔다. 장부의 자리는 tests/test_paths.py가 본다. 상한에서 멈추는지 보는 다른
    시험들은 이 이름을 가져다 써서, 판을 올릴 때 숫자를 고칠 곳은 여기 하나다.
    """
    assert (TOTAL_LIMIT_USD, RESERVE_USD, TOTAL_NAME) == (20, 1, "v0.4 전체")


def test_record_holds_the_whole_run() -> None:
    run, meter = asked()
    record = record_of(run, meter)
    assert (record["started_at"], record["elapsed_s"]) == ("2026-12-22T09:30:05+09:00", 3.142)
    assert (record["question"], record["prompt_version"], record["prompt_sha256"]) == (QUESTION, 1, "abc")
    assert (record["outcome"], record["detail"]) == ("answer", "")
    assert record["answer"]["status"] == "answered" and record["answer"]["rows"] == ((3,),)
    assert record["cost_usd"] == 0.0166  # 0.0158 + 0.0008 (tests/test_meter.py)
    first, second = record["calls"]
    assert (first["cost_usd"], first["stop_reason"], first["model"]) == (0.0158, "tool_use", FAKE_MODEL_NAME)
    assert first["usage"] == fake_usage(100, 20, written=3_000) and second["error"] is None
    (sql,) = record["sql"]
    assert (sql["query"], sql["rows"], sql["elapsed_s"], sql["error"]) == (
        "SELECT 7",
        ((7, None), (8, "가")),
        0.123,
        None,
    )
    assert [message["role"] for message in record["messages"]] == ["user", "assistant", "tool", "assistant"]
    # 메시지의 내용은 받은 그대로다(생각 블록의 서명까지).
    assert record["messages"][1]["content"] == run.messages[1].content
    assert record["messages"][2]["tool_call_id"] == "toolu_fake_01" and record["messages"][2]["status"] == "success"
    assert record["messages"][2]["content"] == run.messages[2].content and "가" in run.messages[2].content


def test_record_tells_a_failed_sql_and_why_there_is_no_answer() -> None:
    meter = Meter(ScriptedModel([ai_sql("SELECT nope"), ai_empty("refusal")]), DEFAULT_MODEL)
    run = Agent(meter, FakeSqlTool(results=[SqlResult(query="SELECT nope", error="가짜 오류")])).ask(QUESTION)
    record = record_of(run, meter)
    assert (record["outcome"], record["answer"]) == ("refusal", None)
    assert record["detail"].startswith("모델이 답하기를 거절했습니다")
    assert record["sql"][0]["error"] == "가짜 오류" and record["messages"][2]["status"] == "error"


def test_record_of_a_run_that_broke_off_keeps_what_was_spent() -> None:
    _, meter = asked()
    record = record_of(None, meter)
    assert (record["outcome"], record["answer"], record["sql"], record["messages"]) == (None, None, [], [])
    assert record["cost_usd"] == 0.0166 and len(record["calls"]) == 2


def test_written_record_reads_back_the_same(tmp_path: Path) -> None:
    path = tmp_path / "없던 폴더" / "records.jsonl"
    run, meter = asked()
    record = record_of(run, meter)
    append_record(path, record)
    append_record(path, {"cost_usd": 0.5, "note": "둘째 줄"})
    first, second = read_records(path)
    assert first == json.loads(json.dumps(record))
    assert second == {"cost_usd": 0.5, "note": "둘째 줄"}


@pytest.mark.parametrize(
    "text", ["\ud83d 짝이 없는 서로게이트", "줄\u2028바꿈처럼 보이는 글자", '\n과 \\와 "', "\x00\x1f"]
)
def test_odd_characters_from_the_model_survive(tmp_path: Path, text: str) -> None:
    path = tmp_path / "records.jsonl"
    append_record(path, {"cost_usd": 0, "answer": text})
    append_record(path, {"cost_usd": 0, "answer": "다음 줄"})
    assert [record["answer"] for record in read_records(path)] == [text, "다음 줄"]


def test_secrets_are_masked_in_the_file(tmp_path: Path) -> None:
    path = tmp_path / "records.jsonl"
    append_record(
        path, {"cost_usd": 0, "answer": f"{FAKE_MODEL_KEY} {FAKE_KEY}"}, secrets=(FAKE_MODEL_KEY, FAKE_KEY, None)
    )
    assert read_records(path)[0]["answer"] == "*** ***"
    assert FAKE_MODEL_KEY not in path.read_text(encoding="utf-8")


def test_masking_does_not_break_the_line(tmp_path: Path) -> None:
    """JSON으로 바꾼 줄을 가리면 serviceKey= 뒤의 글자와 함께 따옴표를 지키던 역슬래시까지 지워진다."""
    path = tmp_path / "records.jsonl"
    append_record(path, {"cost_usd": 0.5, "question": 'serviceKey=abc"def 는 무엇인가요', "answer": "다음 값"})
    assert read_records(path) == [
        {"cost_usd": 0.5, "question": 'serviceKey=***"def 는 무엇인가요', "answer": "다음 값"}
    ]


def test_secret_that_looks_different_in_json_is_masked_too(tmp_path: Path) -> None:
    """도구 결과의 글은 그 자체가 JSON이라, 따옴표나 역슬래시가 든 비밀 값은 거기에 다른 모양으로 들어 있다."""
    path = tmp_path / "records.jsonl"
    record = {
        "cost_usd": 0,
        "sql": [{"rows": ((FAKE_QUOTED_SECRET, 7), (None, True))}],
        "messages": [{"content": json.dumps({"rows": [[FAKE_QUOTED_SECRET]]}), FAKE_QUOTED_SECRET: 1.5}],
    }
    append_record(path, record, secrets=(secret for secret in (None, FAKE_QUOTED_SECRET)))
    assert read_records(path) == [
        {
            "cost_usd": 0,
            "sql": [{"rows": [["***", 7], [None, True]]}],
            "messages": [{"content": '{"rows": [["***"]]}', "***": 1.5}],
        }
    ]


def test_record_after_a_file_that_ends_mid_line_starts_a_new_line(tmp_path: Path) -> None:
    """깨진 줄을 손으로 빼고 줄바꿈 없이 저장한 파일에 이어 써도 앞 줄에 붙지 않는다."""
    path = tmp_path / "records.jsonl"
    append_record(path, {"cost_usd": 0.02})
    path.write_bytes(path.read_bytes().removesuffix(b"\n"))
    append_record(path, {"cost_usd": 0.5})
    assert [record["cost_usd"] for record in read_records(path)] == [0.02, 0.5]
    assert path.read_bytes().count(b"\n") == 2


def test_record_in_an_empty_file_is_the_first_line(tmp_path: Path) -> None:
    path = tmp_path / "records.jsonl"
    path.touch()
    append_record(path, {"cost_usd": 0.02})
    assert path.read_text(encoding="utf-8") == '{"cost_usd": 0.02}\n'


def test_no_file_means_nothing_was_run(tmp_path: Path) -> None:
    assert read_records(tmp_path / "records.jsonl") == []
    assert (spent_in(tmp_path / "records.jsonl"), spent_usd(tmp_path / "없는 폴더")) == (0, 0)


@pytest.mark.parametrize("broken", ['{"cost_usd": 1', "", "\n"])
def test_broken_line_stops_instead_of_being_skipped(tmp_path: Path, broken: str) -> None:
    """건너뛰면 그 줄에 쓴 돈이 상한 계산에서 빠진다."""
    path = tmp_path / "records.jsonl"
    path.write_text('{"cost_usd": 1}\n' + broken + "\n", encoding="utf-8")
    with pytest.raises(EvaluateError, match="2번째 줄을 읽지 못했습니다"):
        spent_in(path)


def test_broken_line_can_be_set_aside_without_losing_its_cost(tmp_path: Path) -> None:
    """CLAUDE.md에 적은 순서대로 하면 다시 읽히고, 깨진 줄에 쓴 돈은 상한에 한 번만 든다."""
    path = tmp_path / "pilot" / "records.jsonl"
    append_record(path, {"cost_usd": 0.2})
    append_record(path, {"cost_usd": 0.3, "detail": "이 줄을 쓰다가 끊겼다"})
    first, second = path.read_text(encoding="utf-8").splitlines(keepends=True)
    path.write_text(first + second[:20], encoding="utf-8", newline="\n")
    with pytest.raises(EvaluateError, match="어떻게 다룰지는 CLAUDE.md에 있습니다"):
        spent_usd(tmp_path)
    path.rename(path.with_name("records_broken_2026-12-23.jsonl"))
    path.write_text(first, encoding="utf-8", newline="\n")
    append_record(tmp_path / "lost" / "records.jsonl", {"cost_usd": 0.3, "note": "2026-12-23, pilot, 쓰다가 끊김"})
    assert read_records(path) == [{"cost_usd": 0.2}]
    assert spent_usd(tmp_path) == Decimal("0.5")


def test_money_is_added_over_every_run(tmp_path: Path) -> None:
    for name, costs in {"pilot": (0.1, 0.2), "ask": (0.7,), "dev-1": ()}.items():
        (tmp_path / name).mkdir()
        for cost in costs:
            append_record(tmp_path / name / "records.jsonl", {"cost_usd": cost})
    assert spent_in(tmp_path / "pilot" / "records.jsonl") == Decimal("0.3")  # 이진 실수로 더하면 0.30000000000000004다
    assert spent_usd(tmp_path) == Decimal("1.0")


@pytest.mark.parametrize(("spent", "stops"), [("0", False), ("2", False), ("2.0001", True), ("3", True), ("5", True)])
def test_a_question_needs_one_dollar_left_to_start(spent: str, stops: bool) -> None:
    refusal = budget_refusal("이 실행", Decimal(spent), Decimal(3))
    assert (refusal is not None) is stops
    if refusal:
        assert refusal == f"이 실행의 상한 3달러까지 1달러가 남지 않았습니다(쓴 돈 {Decimal(spent):.2f}달러)"
