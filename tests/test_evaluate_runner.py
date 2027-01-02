"""실행기 시험: 도는 순서, 바로 쓰는 기록, 비용 상한, 오류를 다루는 규칙, 이어 하기.

모델과 SQL 도구는 가짜이고 기록 파일은 임시 폴더에 쓴다. DB와 네트워크를 쓰지 않는다.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import anthropic
import httpx2
import psycopg
import pytest
from fake_model import FakeSqlTool, ScriptedModel, ai_answer, ai_empty, ai_sql, ai_text, answer_json, fake_usage
from fake_set import make_question
from fakes import FAKE_MODEL_KEY
from langchain_core.messages import AIMessage

from real_estate_qa_agent.evaluate import runner
from real_estate_qa_agent.evaluate.runner import Budget, Job, Runner, attempts, fatal, make_jobs, remaining
from real_estate_qa_agent.graph import Agent
from real_estate_qa_agent.meter import CallFailure, Meter
from real_estate_qa_agent.model import DEFAULT_MODEL
from real_estate_qa_agent.records import TOTAL_LIMIT_USD, TOTAL_NAME, append_record, read_records
from real_estate_qa_agent.report import KST
from real_estate_qa_agent.sqltool import SqlResult

QUESTIONS = [make_question(question_id) for question_id in ("A01", "A02", "B01", "D01")]
CENT = fake_usage(2_500, 0)  # 입력 2,500토큰은 0.01달러다


def ours(reply: AIMessage, usage: dict[str, Any] | None = None) -> AIMessage:
    """요청한 모델이 답한 것으로 이름을 맞춘 응답."""
    reply.response_metadata |= {"model": DEFAULT_MODEL, "usage": usage or CENT}
    return reply


def answer(usage: dict[str, Any] | None = None) -> AIMessage:
    return ours(ai_answer(), usage)


def api_error(status: int = 500, message: str = "가짜 오류", body: dict | None = None) -> anthropic.APIStatusError:
    request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    return anthropic.APIStatusError(message, response=httpx2.Response(status, request=request), body=body)


class Bench:
    """임시 폴더의 실행 하나. replies를 바꿔 가며 같은 실행을 여러 번 이어 돌린다."""

    def __init__(self, root: Path) -> None:
        self.root, self.folder = root, root / "dev-1"
        self.path = self.folder / "records.jsonl"
        self.model = ScriptedModel([])

    def run(
        self,
        replies: Sequence[AIMessage | BaseException],
        *,
        jobs: Sequence[Job] | None = None,
        limit: str = "10",
        tool: Any = None,
        **options: Any,
    ) -> str | None:
        self.model = ScriptedModel(replies)
        meter = Meter(self.model, DEFAULT_MODEL)
        budget = Budget(self.root, self.folder, Decimal(limit))
        agent = Agent(meter, tool or FakeSqlTool())
        return Runner(agent, meter, jobs or make_jobs(QUESTIONS, 1), budget, **options).run()

    @property
    def records(self) -> list[dict[str, Any]]:
        return read_records(self.path)

    @property
    def places(self) -> list[tuple[str, int, int]]:
        return [(record["question_id"], record["repeat"], record["attempt"]) for record in self.records]


@pytest.fixture
def bench(runs_dir: Path) -> Bench:
    return Bench(runs_dir)


# ---- 다 도는 실행


def test_each_round_asks_every_question_once(bench: Bench) -> None:
    assert bench.run([answer() for _ in range(8)], jobs=make_jobs(QUESTIONS, 2)) is None
    ids = [question.id for question in QUESTIONS]
    assert bench.places == [*((i, 1, 1) for i in ids), *((i, 2, 1) for i in ids)]
    assert [messages[-1].content for messages in bench.model.calls] == [f"{i}의 질문 글" for i in ids] * 2


def test_record_has_the_question_the_stamp_and_the_run(bench: Bench) -> None:
    results = [SqlResult(query="SELECT 7", columns=("n",), rows=((7,),))]
    replies = [ours(ai_sql("SELECT 7")), answer()]
    bench.run(replies, jobs=make_jobs(QUESTIONS[:1], 1), tool=FakeSqlTool(results=results), stamp={"commit": "abc"})
    (record,) = bench.records
    assert (record["commit"], record["question_id"], record["halt"]) == ("abc", "A01", None)
    assert (record["question"], record["outcome"], record["cost_usd"]) == ("A01의 질문 글", "answer", 0.02)
    assert record["sql"][0]["rows"] == [[7]] and len(record["calls"]) == 2


def test_record_has_the_time_the_question_started(bench: Bench, monkeypatch: pytest.MonkeyPatch) -> None:
    class Clock:
        """물을 때마다 1분씩 가는 시계."""

        minute = 0

        @classmethod
        def now(cls, zone: Any) -> datetime:
            cls.minute += 1
            return datetime(2026, 12, 22, 9, 0, tzinfo=zone) + timedelta(minutes=cls.minute)

    monkeypatch.setattr(runner, "datetime", Clock)
    bench.run([answer(), answer()], jobs=make_jobs(QUESTIONS[:2], 1))
    started = [datetime(2026, 12, 22, 9, minute, tzinfo=KST).isoformat() for minute in (1, 2)]
    assert [record["started_at"] for record in bench.records] == started


def test_runs_that_end_without_an_answer_are_not_run_again(bench: Bench) -> None:
    """거절, 잘림, 형식 깨짐은 모델이 낸 결과다. 다시 물으면 좋은 답이 나올 때까지 묻는 것이 된다."""
    replies = [ours(ai_empty("refusal")), ours(ai_text("{", "max_tokens")), ours(ai_text("글")), answer()]
    assert bench.run(replies) is None
    assert [record["outcome"] for record in bench.records] == ["refusal", "truncated", "bad_format", "answer"]
    assert bench.run([]) is None  # 다시 돌려도 부르지 않는다


def test_screen_shows_numbers_but_not_the_question_or_the_answer(
    bench: Bench, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    tool = FakeSqlTool(results=[SqlResult(query="SELECT 비밀", columns=("n",), rows=(("비밀 값",),))])
    replies = [ours(ai_sql("SELECT 비밀")), ours(ai_text(answer_json(answer_text="비밀 답", rows=[["비밀 값"]])))]
    bench.run(replies, jobs=make_jobs(QUESTIONS[:1], 1), tool=tool, limit="3")
    assert "[1/1] A01 1회차: 답, " in caplog.text
    assert f"SQL 1번, 0.0200달러 (이 실행 0.02/3달러, {TOTAL_NAME} 0.02/{TOTAL_LIMIT_USD}달러)" in caplog.text
    assert "질문 글" not in caplog.text and "비밀" not in caplog.text


def test_quiet_run_leaves_the_screen_alone(bench: Bench, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    bench.run([answer()], jobs=make_jobs(QUESTIONS[:1], 1), level=logging.DEBUG)
    assert caplog.text == "" and len(bench.records) == 1


def test_secrets_never_reach_the_file(bench: Bench) -> None:
    leaking = ours(ai_text(answer_json(answer_text=f"키는 {FAKE_MODEL_KEY}")))
    bench.run([leaking], jobs=make_jobs(QUESTIONS[:1], 1), secrets=(FAKE_MODEL_KEY,))
    assert bench.records[0]["answer"]["answer_text"] == "키는 ***"
    assert FAKE_MODEL_KEY not in bench.path.read_text(encoding="utf-8")


# ---- 비용 상한


def test_run_stops_before_a_question_when_less_than_a_dollar_is_left(bench: Bench) -> None:
    half = fake_usage(125_000, 0)  # 0.5달러
    stopped = bench.run([answer(half) for _ in range(4)], limit="2")
    # 0 → 0.5 → 1.0달러까지는 1달러가 남아 시작한다. 1.5달러를 쓴 뒤에는 0.5달러만 남아 시작하지 않는다.
    assert stopped == "이 실행의 상한 2달러까지 1달러가 남지 않았습니다(쓴 돈 1.50달러)"
    assert bench.places == [("A01", 1, 1), ("A02", 1, 1), ("B01", 1, 1)]
    # 상한을 올려 같은 실행을 다시 돌리면 남은 문항만 부른다.
    assert bench.run([answer(half)], limit="3") is None
    assert [place[0] for place in bench.places] == ["A01", "A02", "B01", "D01"]


def test_started_question_runs_to_its_end(bench: Bench) -> None:
    dear = fake_usage(500_000, 0)  # 2달러
    stopped = bench.run([ours(ai_sql("SELECT 1"), dear), answer(dear)], limit="1")
    assert stopped.endswith("(쓴 돈 4.00달러)")
    assert [record["outcome"] for record in bench.records] == ["answer"]


# 이 판의 상한까지 1달러가 남지 않아 멈추는 때의 글. 시험들은 0.99달러가 남은 데서 멈춘다.
STOPPED_AT_THE_TOTAL = f"{TOTAL_NAME}의 상한 {TOTAL_LIMIT_USD}달러까지 1달러가 남지 않았습니다(쓴 돈 {float(TOTAL_LIMIT_USD) - 0.99:.2f}달러)"


def test_total_limit_counts_every_run_and_ask(bench: Bench) -> None:
    for name, cost in (("pilot", float(TOTAL_LIMIT_USD) - 10), ("ask", 9.0)):
        append_record(bench.root / name / "records.jsonl", {"cost_usd": cost})
    stopped = bench.run([answer()], limit="10")
    # 1달러가 남아 하나를 시작하고, 그 하나에 0.01달러를 쓴 뒤에 멈춘다.
    assert stopped == STOPPED_AT_THE_TOTAL
    assert len(bench.records) == 1


def test_limit_of_the_run_is_checked_before_a_retry_too(bench: Bench) -> None:
    """오류로 끝난 문항을 다시 묻는 단계에서도 물을 때마다 상한을 본다. 첫 시도에서만 보면 상한을 넘겨 묻는다."""
    dollar, half = fake_usage(250_000, 0), fake_usage(125_000, 0)
    stopped = bench.run([api_error(), answer(dollar), answer(dollar), answer(half), answer()], limit="3")
    # 첫 바퀴에 2.5달러를 써서 0.5달러만 남았다. 오류로 끝난 A01을 다시 묻지 않고 멈춘다.
    assert stopped == "이 실행의 상한 3달러까지 1달러가 남지 않았습니다(쓴 돈 2.50달러)"
    assert bench.places == [("A01", 1, 1), ("A02", 1, 1), ("B01", 1, 1), ("D01", 1, 1)]
    assert len(bench.model.calls) == 4  # 다섯째 응답은 쓰이지 않았다
    # 상한을 올려 같은 실행을 다시 돌리면 남은 재시도만 한다.
    assert bench.run([answer()], limit="9") is None
    assert bench.places[4:] == [("A01", 1, 2)]


def test_limit_of_the_version_is_checked_before_a_retry_too(bench: Bench) -> None:
    append_record(bench.root / "ask" / "records.jsonl", {"cost_usd": float(TOTAL_LIMIT_USD) - 1.01})
    stopped = bench.run([api_error(), answer(), answer(), answer()], jobs=make_jobs(QUESTIONS[:3], 1), limit="10")
    # 남은 돈이 1.01 → 1.00 → 0.99달러다. 다시 묻기 전에 0.99달러만 남았다.
    assert stopped == STOPPED_AT_THE_TOTAL
    assert bench.places == [("A01", 1, 1), ("A02", 1, 1), ("B01", 1, 1)]
    assert len(bench.model.calls) == 3


# ---- 지나가는 오류


def test_failed_question_is_tried_once_more_at_the_end(bench: Bench) -> None:
    replies = [answer(), api_error(), answer(), answer(), answer()]
    assert bench.run(replies) is None
    assert bench.places == [("A01", 1, 1), ("A02", 1, 1), ("B01", 1, 1), ("D01", 1, 1), ("A02", 1, 2)]
    assert [record["outcome"] for record in bench.records] == ["answer", "error", "answer", "answer", "answer"]


def test_question_that_fails_twice_is_left_as_an_error(bench: Bench) -> None:
    assert bench.run([answer(), api_error(), answer(), answer(), api_error()]) is None
    assert [record["outcome"] for record in attempts(bench.records)["A02", 1]] == ["error", "error"]
    assert bench.run([]) is None  # 이어 돌려도 세 번째는 없다


def test_retry_waits_for_the_whole_run_even_across_restarts(bench: Bench) -> None:
    """상한에 닿아 멈췄다 이어 하는 때에도, 새 문항을 모두 돈 뒤에 오류를 다시 돌린다."""
    dollar = fake_usage(250_000, 0)
    assert bench.run([api_error(), answer(dollar), answer(dollar)], limit="2.5") is not None
    assert bench.run([answer(), answer()], limit="9") is None
    assert bench.places == [("A01", 1, 1), ("A02", 1, 1), ("B01", 1, 1), ("D01", 1, 1), ("A01", 1, 2)]


@pytest.mark.parametrize("status", [500, 400])
def test_three_errors_in_a_row_stop_the_run_and_do_not_count_as_tries(bench: Bench, status: int) -> None:
    """처음 묻는 단계에서는 400도 센다. 서로 다른 세 문항이 잇달아 400이면 문항이 아니라 바깥의 원인일 수 있다."""
    stopped = bench.run([answer(), api_error(status), api_error(status), api_error(status)])
    assert stopped.startswith("오류가 3번 이어졌습니다: APIStatusError")
    assert [record["halt"] and record["halt"]["voids"] for record in bench.records] == [None, None, None, 3]
    assert set(attempts(bench.records)) == {("A01", 1)}
    # 원인을 고치고 다시 돌리면 세 문항을 모두 처음 시도로 부른다.
    assert bench.run([answer(), answer(), answer()]) is None
    assert bench.places[4:] == [("A02", 1, 1), ("B01", 1, 1), ("D01", 1, 1)]


def test_an_answer_between_errors_restarts_the_count(bench: Bench) -> None:
    jobs = make_jobs(QUESTIONS, 2)
    first_pass = [api_error(), api_error(), answer(), api_error(), api_error(), answer(), answer(), answer()]
    assert bench.run([*first_pass, answer(), answer(), answer(), answer()], jobs=jobs) is None
    assert sum(record["outcome"] == "error" for record in bench.records) == 4


def test_question_that_always_breaks_the_request_does_not_hold_up_the_run(bench: Bench) -> None:
    """한 문항의 세 회차가 모두 400이면 다시 묻는 단계에서 오류가 세 번 이어진다. 그래도 끝까지 돌고 또 묻지 않는다."""
    jobs, bad = make_jobs(QUESTIONS, 3), api_error(400)
    assert bench.run([answer(), bad, answer(), answer()] * 3 + [bad] * 3, jobs=jobs) is None
    assert [record["halt"] for record in bench.records] == [None] * 15
    tries = attempts(bench.records)
    assert [[record["outcome"] for record in tries["A02", repeat]] for repeat in (1, 2, 3)] == [["error"] * 2] * 3
    assert bench.run([], jobs=jobs) is None


@pytest.mark.parametrize("status", [500, 429, 404])
def test_other_errors_in_a_row_still_stop_the_retries(bench: Bench, status: int) -> None:
    """다시 묻는 단계에서 세지 않는 것은 400뿐이다. 400이 아닌 4xx도 서버 쪽 오류와 같이 센다."""
    jobs, bad = make_jobs(QUESTIONS, 3), api_error(status)
    stopped = bench.run([answer(), bad, answer(), answer()] * 3 + [bad] * 3, jobs=jobs)
    assert stopped.startswith("오류가 3번 이어졌습니다: APIStatusError")
    assert bench.records[-1]["halt"]["voids"] == 3
    assert bench.run([answer()] * 3, jobs=jobs) is None  # 시도로 세지 않았으므로 세 번을 다시 묻는다


def test_broken_request_between_server_errors_restarts_the_count(bench: Bench) -> None:
    """다시 묻는 단계의 400은 서버가 답한 것이다. 앞뒤의 서버 오류를 잇달아 난 것으로 세지 않는다."""
    jobs = make_jobs(QUESTIONS, 2)
    first_pass = [answer(), api_error(), api_error(), answer()] * 2
    assert bench.run([*first_pass, api_error(), api_error(), api_error(400), api_error()], jobs=jobs) is None
    assert [record["halt"] for record in bench.records] == [None] * 12


# ---- 실행 전체를 멈추는 오류


SPENT_OUT = "You have reached your specified workspace API usage limits. You will regain access on 2027-01-01."


@pytest.mark.parametrize(
    ("status", "message", "details", "why"),
    [
        (401, "invalid x-api-key", None, "모델 키가 맞지 않습니다(401)"),
        (402, "가짜 결제 오류", None, "결제 정보에 문제가 있습니다(402)"),
        (403, "가짜 권한 오류", None, "모델 키에 권한이 없습니다(403)"),
        (429, "가짜 한도 오류", {"error_code": "enforced_spend_limit_reached"}, "사용 등급의 월 한도에 닿았습니다"),
        (429, "가짜 한도 오류", {"error_code": "contract_spend_limit_reached"}, "계약의 지출 한도에 닿았습니다"),
        (400, SPENT_OUT, None, "Console에서 건 지출 한도에 닿았습니다"),
        (400, "Your credit balance is too low to access the API.", None, "크레딧 잔액이 모자랍니다"),
    ],
)
def test_errors_that_every_question_would_meet_stop_at_once(
    bench: Bench, status: int, message: str, details: dict | None, why: str
) -> None:
    body = {"type": "error", "error": {"type": "가짜", "message": message, "details": details}}
    stopped = bench.run([answer(), api_error(status, message, body)])
    assert stopped.startswith(f"{why}: APIStatusError")
    assert bench.records[-1]["halt"]["voids"] == 1
    assert set(attempts(bench.records)) == {("A01", 1)}
    assert bench.run([answer(), answer(), answer()]) is None
    assert bench.places == [("A01", 1, 1), ("A02", 1, 1), ("A02", 1, 1), ("B01", 1, 1), ("D01", 1, 1)]


@pytest.mark.parametrize(
    ("status", "code"),
    # ramp_limit_exceeded는 지출 한도가 아니라 사용량이 느는 속도의 제한이다. 기다리면 풀린다.
    [(400, None), (404, None), (429, None), (429, "ramp_limit_exceeded"), (500, None), (529, None), (None, None)],
)
def test_other_errors_may_belong_to_one_question(status: int | None, code: str | None) -> None:
    assert fatal(CallFailure("이름", status, "종류", code, "messages.1: 가짜 오류")) is None


def test_answer_from_another_model_stops_the_run(bench: Bench) -> None:
    stopped = bench.run([ai_answer()])
    assert stopped == f"요청한 모델은 {DEFAULT_MODEL}인데 fake-model-for-tests이(가) 답했습니다"
    assert attempts(bench.records) == {} and bench.records[0]["cost_usd"] > 0


def test_answer_from_another_model_is_not_counted_as_a_try(bench: Bench) -> None:
    """다른 모델이 답한 기록은 그 문항의 시도로 세지 않는다. 그 앞에서 끝난 문항은 그대로 센다."""
    stopped = bench.run([answer(), ai_answer()])
    assert stopped == f"요청한 모델은 {DEFAULT_MODEL}인데 fake-model-for-tests이(가) 답했습니다"
    assert bench.records[-1]["halt"]["voids"] == 1
    assert set(attempts(bench.records)) == {("A01", 1)}
    # 까닭을 없애고 다시 돌리면 걸린 문항부터 처음 시도로 묻는다.
    assert bench.run([answer(), answer(), answer()]) is None
    assert bench.places == [("A01", 1, 1), ("A02", 1, 1), ("A02", 1, 1), ("B01", 1, 1), ("D01", 1, 1)]


class Breaking(FakeSqlTool):
    """SQL을 돌리려 하면 정해 둔 예외를 내는 도구."""

    def __init__(self, exc: BaseException) -> None:
        super().__init__()
        self.exc = exc

    def run(self, query: str) -> SqlResult:
        raise self.exc


def test_lost_database_stops_the_run_and_keeps_what_was_spent(bench: Bench, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    broken = Breaking(psycopg.OperationalError("가짜 연결 끊김\n"))
    assert bench.run([ours(ai_sql("SELECT 1"))], tool=broken) == "DB 연결이 끊겼습니다: 가짜 연결 끊김"
    assert "[1/4] A01 1회차: 도중에 끊김, " in caplog.text
    (record,) = bench.records
    assert (record["outcome"], record["cost_usd"], len(record["calls"])) == (None, 0.01, 1)
    assert attempts(bench.records) == {}
    assert bench.run([answer() for _ in range(4)]) is None  # 걸린 문항부터 다시 부른다


def test_ctrl_c_stops_the_run_and_keeps_what_was_spent(bench: Bench) -> None:
    broken = Breaking(KeyboardInterrupt())
    assert bench.run([ours(ai_sql("SELECT 1"))], tool=broken) == "사람이 멈췄습니다(Ctrl+C)"
    assert bench.records[0]["cost_usd"] == 0.01 and attempts(bench.records) == {}


def halting_retry(kind: str) -> tuple[AIMessage | BaseException, Any, str]:
    """다시 묻는 단계에서 실행 전체를 멈추게 하는 응답, 그때 쓸 SQL 도구, 멈춘 까닭의 앞머리."""
    if kind == "모델 키":
        return api_error(401, "invalid x-api-key"), None, "모델 키가 맞지 않습니다(401): APIStatusError"
    if kind == "지출 한도":  # 이것도 400이다. 문항이 원인인 400으로 여기고 넘어가면 안 된다
        return api_error(400, SPENT_OUT), None, "Console에서 건 지출 한도에 닿았습니다: APIStatusError"
    if kind == "다른 모델":
        return ai_answer(), None, f"요청한 모델은 {DEFAULT_MODEL}인데"
    if kind == "Ctrl+C":
        return ours(ai_sql("SELECT 1")), Breaking(KeyboardInterrupt()), "사람이 멈췄습니다(Ctrl+C)"
    lost = Breaking(psycopg.OperationalError("가짜 연결 끊김\n"))
    return ours(ai_sql("SELECT 1")), lost, "DB 연결이 끊겼습니다: 가짜 연결 끊김"


@pytest.mark.parametrize("kind", ["모델 키", "지출 한도", "다른 모델", "Ctrl+C", "DB 끊김"])
def test_stop_during_the_retries_stops_the_run(bench: Bench, kind: str) -> None:
    """오류를 다시 묻는 단계에서 온 멈춤도 실행 전체를 멈춘다. 무시하면 같은 일을 겪을 다음 문항으로 넘어간다."""
    reply, tool, why = halting_retry(kind)
    # 첫 바퀴에서 A01과 A02가 오류로 끝난다. 다시 묻는 단계의 첫 문항(A01)에서 멈춤이 온다.
    stopped = bench.run([api_error(), api_error(), answer(), answer(), reply, answer()], tool=tool)
    assert stopped is not None and stopped.startswith(why)
    assert bench.places == [("A01", 1, 1), ("A02", 1, 1), ("B01", 1, 1), ("D01", 1, 1), ("A01", 1, 2)]
    assert bench.records[-1]["halt"]["voids"] == 1
    assert len(bench.model.calls) == 5  # A02는 다시 묻지 않았다
    # 멈춤에 걸린 재시도는 시도로 세지 않는다. 까닭을 없애고 다시 돌리면 두 문항을 모두 다시 묻는다.
    assert [len(tries) for tries in attempts(bench.records).values()] == [1, 1, 1, 1]
    assert bench.run([answer(), answer()]) is None
    assert bench.places[5:] == [("A01", 1, 2), ("A02", 1, 2)]


def test_bug_is_raised_after_it_is_recorded(bench: Bench) -> None:
    with pytest.raises(ZeroDivisionError):
        bench.run([ours(ai_sql("SELECT 1"))], tool=Breaking(ZeroDivisionError("가짜 버그")))
    (record,) = bench.records
    assert record["halt"] == {"why": "코드의 오류입니다: ZeroDivisionError: 가짜 버그", "voids": 1}
    assert record["cost_usd"] == 0.01


def test_every_question_is_on_disk_before_the_next_one_starts(bench: Bench) -> None:
    seen: list[int] = []

    class Watching(ScriptedModel):
        def invoke(self, *args: Any, **kwargs: Any) -> AIMessage:
            seen.append(len(bench.records))
            return super().invoke(*args, **kwargs)

    meter = Meter(Watching([answer() for _ in range(4)]), DEFAULT_MODEL)
    budget = Budget(bench.root, bench.folder, Decimal(10))
    Runner(Agent(meter, FakeSqlTool()), meter, make_jobs(QUESTIONS, 1), budget).run()
    assert seen == [0, 1, 2, 3]


# ---- 기록에서 끝난 것을 구하기


def line(question_id: str, outcome: str | None, voids: int | None = None, repeat: int = 1) -> dict[str, Any]:
    halt = None if voids is None else {"why": "가짜", "voids": voids}
    return {"question_id": question_id, "repeat": repeat, "outcome": outcome, "halt": halt}


def test_remaining_is_worked_out_from_the_records_alone() -> None:
    jobs = make_jobs(QUESTIONS, 1)
    records = [
        line("A01", "answer"),
        line("A02", "error"),
        line("B01", None, voids=1),  # 시도로 세지 않는다
        line("B01", "error"),
        line("A02", "error"),
    ]

    def ids(found: list[Job]) -> list[str]:
        return [job.question.id for job in found]

    fresh, failed_once = remaining(jobs, records)
    assert (ids(fresh), ids(failed_once)) == (["D01"], ["B01"])
    # 세 번 이어진 오류는 앞의 두 줄까지 지운다. 그보다 앞의 줄은 그대로다.
    fresh, failed_once = remaining(
        jobs, [*records[:1], line("A02", "error"), line("B01", "error"), line("D01", "error", 3)]
    )
    assert (ids(fresh), ids(failed_once)) == (["A02", "B01", "D01"], [])


def test_repeats_are_counted_apart() -> None:
    fresh, _ = remaining(make_jobs(QUESTIONS[:2], 2), [line("A01", "answer"), line("A02", "answer", repeat=2)])
    assert [job.key for job in fresh] == [("A02", 1), ("A01", 2)]
