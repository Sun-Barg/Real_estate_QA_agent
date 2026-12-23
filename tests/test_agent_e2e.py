"""끝에서 끝까지: 실제 ChatAnthropic(가짜 전송 계층), 그래프, 실제 SqlTool(임시 스키마와 임시 읽기 계정).

가짜인 것은 Claude API의 응답뿐이다. 요청을 만드는 설치본, 그래프, SQL 도구, DB 계정의 권한은 실제 것이다.

보는 것:

- 대화가 요청마다 뒤에만 붙고, 이미 보낸 부분은 바뀌지 않는다. model, system, tools 같은 나머지도 요청마다 같다.
- API가 준 assistant 턴의 블록(생각 블록의 서명 포함)이 다음 요청에 받은 그대로 실린다.
- SQL이 실제 DB에서 읽기 전용 계정으로 돌고, 그 결과가 tool_result로 실린다.

이 모델은 이미 보낸 대화가 바뀐 요청을 400으로 거절한다(Claude API 문서, 2026-12-22에 읽음). 이 시험은 설치본이
보내는 요청이 그 조건에 맞는 모양인지만 본다. 실제 API는 시범 실행(2026-12-23)에서 도구 호출 블록만 든 대화를
받아들였다. 생각 블록이 든 대화도 받아 주는지는 아직 보지 못했다(docs/design_v0.2.md의 '아직 확인하지 못한 것').
가짜 응답의 tool_use에 넣은 caller는 시범의 기록과 같다. text 블록의 citations: null이 실제로 오는지는 모른다.
"""

from __future__ import annotations

import json
from typing import Any

import anthropic
import httpx2
import pytest
from conftest import AgentDb
from fake_model import FakeClaudeApi, answer_json, api_message, api_text, api_thinking, api_tool_use, fake_usage
from fakes import FAKE_MODEL_KEY, items_for, unit_with

from real_estate_qa_agent import db
from real_estate_qa_agent.cache import UnitKey
from real_estate_qa_agent.graph import Agent, Outcome, Usage
from real_estate_qa_agent.model import build_model
from real_estate_qa_agent.sqltool import SqlLimits, SqlTool

QUESTION = "2024년 7월 종로구 거래는 몇 건인가요?"
COUNT_SQL = 'SELECT count(*) AS "거래 건수" FROM apt_trade_not_cancelled'
UNIT = UnitKey("11110", "202407")


@pytest.fixture
def loaded(agent_db: AgentDb) -> AgentDb:
    """거래 세 건(하나는 해제된 것)이 든 임시 스키마."""
    items = items_for(UNIT, 3)
    items[0]["cdealType"] = "O"
    items[0]["cdealDay"] = "24.08.01"
    db.replace_unit(agent_db.owner, *unit_with(UNIT, items))
    return agent_db


def make_agent(agent_db: AgentDb, api: FakeClaudeApi, limits: SqlLimits | None = None) -> Agent:
    limits = limits or SqlLimits()
    client = anthropic.DefaultHttpxClient(transport=api.transport())
    model = build_model(FAKE_MODEL_KEY, limits=limits, http_client=client)
    return Agent(model, SqlTool(agent_db.agent, limits))


def answer_reply(**overrides: Any) -> dict[str, Any]:
    return api_message([api_thinking("sig-last"), api_text(answer_json(**overrides))], "end_turn")


def error_reply(status: int, kind: str) -> httpx2.Response:
    body = {"type": "error", "error": {"type": kind, "message": "가짜 오류"}, "request_id": "req_fake_01"}
    return httpx2.Response(status, json=body, headers={"retry-after-ms": "1"})


def test_question_to_answer_through_the_real_stack(loaded: AgentDb) -> None:
    replies = [
        api_message(
            [api_thinking("sig-1"), api_tool_use("SELECT nope FROM apt_trade", "toolu_fake_01")],
            "tool_use",
            usage=fake_usage(900, 50, written=4_000),
        ),
        api_message(
            [api_thinking("sig-2"), api_text("열 이름을 고쳐 다시 셉니다."), api_tool_use(COUNT_SQL, "toolu_fake_02")],
            "tool_use",
            usage=fake_usage(60, 40, read=4_900),
        ),
        api_message(
            [api_thinking("sig-3"), api_text(answer_json(sql=COUNT_SQL, rows=[[2]]))],
            "end_turn",
            usage=fake_usage(80, 90, read=4_900),
        ),
    ]
    api = FakeClaudeApi(replies)
    run = make_agent(loaded, api).ask(QUESTION)

    assert run.outcome is Outcome.ANSWER and run.answer.rows == ((2,),)
    # SQL은 실제 DB에서 돌았다. 첫 호출은 DB가 오류를 냈고, 둘째는 해제된 한 건을 뺀 두 건을 셌다.
    failed, counted = run.sql_results
    assert failed.sqlstate == "42703" and "nope" in failed.error
    assert (counted.columns, counted.rows) == (("거래 건수",), ((2,),))
    assert run.usage == Usage(
        requests=3,
        input_tokens=1_040,
        output_tokens=180,
        cache_creation_input_tokens=4_000,
        cache_read_input_tokens=9_800,
    )

    bodies = api.bodies
    assert len(bodies) == 3
    # 요청마다 달라지는 것은 messages뿐이다.
    rest = [{name: value for name, value in body.items() if name != "messages"} for body in bodies]
    assert rest[0] == rest[1] == rest[2]
    # messages는 뒤에만 붙는다: 받은 응답 하나와 도구 결과 하나.
    for earlier, later in zip(bodies, bodies[1:], strict=False):
        assert later["messages"][: len(earlier["messages"])] == earlier["messages"]
        assert len(later["messages"]) == len(earlier["messages"]) + 2

    messages = bodies[2]["messages"]
    assert [message["role"] for message in messages] == ["user", "assistant", "user", "assistant", "user"]
    assert messages[0] == {"role": "user", "content": QUESTION}
    # assistant 턴은 API가 준 블록 그대로다(생각 블록의 서명, 도구 호출의 id와 caller까지).
    assert messages[1]["content"] == replies[0]["content"]
    # 하나가 다르다: 설치본은 text 블록에서 값이 없는 citations(null)를 빼고 보낸다. 글은 같다. 문서는 API가 JSON을
    # 읽은 값으로 비교한다고만 적어, 빠진 null을 바뀐 것으로 치는지는 알 수 없다(실제 호출로 확인하지 못했다).
    thinking, text, tool_use = replies[1]["content"]
    assert text == {"type": "text", "text": "열 이름을 고쳐 다시 셉니다.", "citations": None}
    assert messages[3]["content"] == [thinking, {"type": "text", "text": "열 이름을 고쳐 다시 셉니다."}, tool_use]
    # 도구 결과는 그 호출의 id에 묶여 가고, DB 오류는 오류로 표시된다.
    assert messages[2]["content"] == [
        {"type": "tool_result", "tool_use_id": "toolu_fake_01", "content": failed.to_model_text(), "is_error": True}
    ]
    assert messages[4]["content"] == [
        {"type": "tool_result", "tool_use_id": "toolu_fake_02", "content": counted.to_model_text(), "is_error": False}
    ]
    assert json.loads(messages[4]["content"][0]["content"]) == {
        "columns": ["거래 건수"],
        "rows": [[2]],
        "row_count": 1,
        "truncated": False,
    }


def test_a_write_requested_by_the_model_changes_nothing(loaded: AgentDb) -> None:
    refusal_text = answer_json(status="out_of_scope", sql=None, columns=[], rows=[], answer_text="자료를 고치지 않습니다.")
    api = FakeClaudeApi(
        [
            api_message([api_thinking(), api_tool_use("DELETE FROM apt_trade")], "tool_use"),
            api_message([api_thinking(), api_text(refusal_text)], "end_turn"),
        ]
    )
    run = make_agent(loaded, api).ask("거래를 모두 지워 줘")
    assert run.outcome is Outcome.ANSWER
    assert run.sql_results[0].error
    assert api.bodies[1]["messages"][2]["content"][0]["is_error"] is True
    assert loaded.owner.execute("SELECT count(*) FROM apt_trade").fetchone()[0] == 3


def test_a_result_that_cannot_be_sent_goes_to_the_model_as_an_error(loaded: AgentDb) -> None:
    """json 값의 짝이 없는 서로게이트를 그대로 실으면 SDK가 다음 요청의 본문을 만들다가 예외를 낸다."""
    api = FakeClaudeApi(
        [api_message([api_thinking(), api_tool_use("""SELECT '"\\ud800"'::json""")], "tool_use"), answer_reply()]
    )
    run = make_agent(loaded, api).ask(QUESTION)
    assert run.outcome is Outcome.ANSWER
    (block,) = api.bodies[1]["messages"][2]["content"]
    assert block["is_error"] is True and "UnicodeEncodeError" in block["content"]


@pytest.mark.parametrize(
    ("content", "reason", "details", "outcome"),
    [
        ([], "refusal", {"type": "refusal", "category": "cyber", "explanation": "가짜 설명"}, Outcome.REFUSAL),
        ([api_thinking(), api_tool_use("DELETE FROM apt_trade")], "max_tokens", None, Outcome.TRUNCATED),
        ([api_thinking(), api_tool_use(COUNT_SQL)], "schema_enforcement_failed", None, Outcome.SCHEMA_FAILED),
        ([api_thinking(), api_text('{"status": "answ')], "schema_enforcement_failed", None, Outcome.SCHEMA_FAILED),
    ],
)
def test_replies_that_stop_early_run_no_sql_and_are_not_sent_again(
    loaded: AgentDb, content: list, reason: str, details: dict | None, outcome: Outcome
) -> None:
    api = FakeClaudeApi([api_message(content, reason, stop_details=details), answer_reply()])
    run = make_agent(loaded, api).ask(QUESTION)
    assert run.outcome is outcome and run.answer is None
    assert run.sql_results == () and len(api.requests) == 1
    assert run.stop_reason == reason


def test_api_error_after_a_tool_call_ends_the_run_as_an_error(loaded: AgentDb) -> None:
    api = FakeClaudeApi(
        [
            api_message([api_thinking(), api_tool_use(COUNT_SQL)], "tool_use", usage=fake_usage(900, 50)),
            error_reply(400, "invalid_request_error"),
            answer_reply(),
        ]
    )
    run = make_agent(loaded, api).ask(QUESTION)
    assert run.outcome is Outcome.ERROR and run.answer is None
    assert "가짜 오류" in run.detail and FAKE_MODEL_KEY not in run.detail
    assert len(api.requests) == 2  # 400은 다시 보내지 않는다
    assert run.usage == Usage(requests=1, input_tokens=900, output_tokens=50)
    assert len(run.sql_results) == 1


def test_overloaded_api_is_tried_three_times_and_then_the_run_is_an_error(loaded: AgentDb) -> None:
    api = FakeClaudeApi([error_reply(529, "overloaded_error") for _ in range(3)] + [answer_reply()])
    run = make_agent(loaded, api).ask(QUESTION)
    assert run.outcome is Outcome.ERROR
    assert len(api.requests) == 3
    assert run.usage == Usage()


def test_call_limit_through_the_real_stack(loaded: AgentDb) -> None:
    api = FakeClaudeApi(
        [
            api_message([api_thinking("sig-1"), api_tool_use(COUNT_SQL, "toolu_fake_01")], "tool_use"),
            api_message([api_thinking("sig-2"), api_tool_use("DELETE FROM apt_trade", "toolu_fake_02")], "tool_use"),
            answer_reply(),
        ]
    )
    run = make_agent(loaded, api, SqlLimits(max_calls=1)).ask(QUESTION)
    assert run.outcome is Outcome.CALL_LIMIT
    assert [result.query for result in run.sql_results] == [COUNT_SQL]
    assert len(api.requests) == 2  # 한도를 넘는 요청을 받은 뒤 모델을 다시 부르지 않는다
    assert "1번" in api.bodies[0]["tools"][0]["description"]  # 한도는 도구 설명으로 모델에게 알린다
