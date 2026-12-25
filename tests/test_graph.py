"""그래프 시험: 길 고르기, 호출 한도, 멈춤 사유, 대화를 뒤에만 붙이는지.

모델과 SQL 도구를 가짜로 끼워 DB와 네트워크 없이 돈다(fake_model.py). 실제 ChatAnthropic과 실제 DB를 잇는
시험은 test_agent_e2e.py에 있다.
"""

from __future__ import annotations

import json

import anthropic
import httpx2
import pytest
from fake_model import (
    FAKE_MODEL_NAME,
    FakeSqlTool,
    ScriptedModel,
    ai_answer,
    ai_empty,
    ai_sql,
    ai_text,
    fake_usage,
)
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.errors import GraphRecursionError
from langsmith import utils as langsmith_utils

from real_estate_qa_agent import graph
from real_estate_qa_agent.answer import Status
from real_estate_qa_agent.graph import OUTCOME_LABELS, Agent, Outcome, Usage, final_text, recursion_limit
from real_estate_qa_agent.prompt import load_prompt
from real_estate_qa_agent.sqltool import TOOL_NAME, SqlLimits, SqlResult

QUESTION = "2024년 7월 종로구 거래는 몇 건인가요?"


def agent_with(replies, *, limits: SqlLimits | None = None, results=()) -> tuple[Agent, ScriptedModel, FakeSqlTool]:
    model = ScriptedModel(replies)
    tool = FakeSqlTool(limits, results)
    return Agent(model, tool), model, tool


def test_one_sql_call_then_answer() -> None:
    agent, _model, tool = agent_with([ai_sql("SELECT count(*) FROM apt_trade_not_cancelled"), ai_answer()])
    run = agent.ask(QUESTION)

    assert run.outcome is Outcome.ANSWER and run.detail == ""
    assert run.answer.status is Status.ANSWERED and run.answer.rows == ((3,),)
    assert tool.queries == ["SELECT count(*) FROM apt_trade_not_cancelled"]
    assert [type(message) for message in run.messages] == [HumanMessage, AIMessage, ToolMessage, AIMessage]
    assert run.messages[0].content == QUESTION
    assert (run.model, run.stop_reason) == (FAKE_MODEL_NAME, "end_turn")
    assert (run.prompt_version, run.prompt_sha256) == (load_prompt().version, load_prompt().sha256)


def test_answer_without_any_sql() -> None:
    reply = ai_answer(status="out_of_scope", sql=None, columns=[], rows=[], answer_text="전세 자료는 없습니다.")
    agent, model, tool = agent_with([reply])
    run = agent.ask("강남구 전세 시세 알려줘")
    assert run.outcome is Outcome.ANSWER and run.answer.status is Status.OUT_OF_SCOPE
    assert tool.queries == [] and len(model.calls) == 1


def test_tool_result_goes_back_as_json_with_the_call_id() -> None:
    result = SqlResult(query="q", columns=("n",), rows=((7,),))
    agent, _model, _tool = agent_with([ai_sql("SELECT 7 AS n"), ai_answer()], results=[result])
    run = agent.ask(QUESTION)
    tool_message = run.messages[2]
    assert tool_message.tool_call_id == "toolu_fake_01" and tool_message.status == "success"
    assert json.loads(tool_message.content) == {"columns": ["n"], "rows": [[7]], "row_count": 1, "truncated": False}
    assert run.sql_results == (result,)


def test_database_error_goes_back_as_an_error_result() -> None:
    failed = SqlResult(query="q", error='column "x" does not exist', sqlstate="42703")
    agent, _model, _tool = agent_with([ai_sql("SELECT x"), ai_sql("SELECT 1"), ai_answer()], results=[failed])
    run = agent.ask(QUESTION)
    assert run.outcome is Outcome.ANSWER
    assert run.messages[2].status == "error"
    assert json.loads(run.messages[2].content) == {"error": 'column "x" does not exist', "sqlstate": "42703"}
    assert len(run.sql_results) == 2  # 오류가 난 호출의 결과도 기록에 남는다


def test_failed_calls_count_toward_the_limit() -> None:
    """오류가 난 호출도 한도에 센다(결정 3의 ⑤). 세지 않으면 틀린 쿼리를 고쳐 보내는 일이 한도 없이 이어진다."""
    limits = SqlLimits(max_calls=2)
    failed = SqlResult(query="q", error='column "x" does not exist', sqlstate="42703")
    replies = [ai_sql("SELECT x"), ai_sql("SELECT y"), ai_sql("SELECT 1")]
    agent, _model, tool = agent_with(replies, limits=limits, results=[failed, failed])
    run = agent.ask(QUESTION)
    assert run.outcome is Outcome.CALL_LIMIT
    assert tool.queries == ["SELECT x", "SELECT y"]  # 세 번째는 실행하지 않았다
    assert "2번 실행한 뒤" in run.detail


def test_history_only_grows_and_earlier_messages_are_untouched() -> None:
    replies = [ai_sql("SELECT 1"), ai_sql("SELECT 2"), ai_answer()]
    agent, model, _tool = agent_with(list(replies))
    agent.ask(QUESTION)

    assert len(model.calls) == 3
    for earlier, later in zip(model.calls, model.calls[1:], strict=False):
        assert len(later) == len(earlier) + 2  # 받은 응답 하나와 도구 결과 하나가 뒤에 붙는다
        assert all(a is b for a, b in zip(earlier, later, strict=False))  # 앞의 메시지는 같은 객체 그대로다
    # 모델이 낸 응답은 받은 객체 그대로 다음 요청에 실린다.
    assert model.calls[1][2] is replies[0]
    assert model.calls[2][2] is replies[0] and model.calls[2][4] is replies[1]


def test_system_prompt_is_the_same_cached_block_in_every_request() -> None:
    agent, model, _tool = agent_with([ai_sql("SELECT 1"), ai_answer()])
    agent.ask(QUESTION)
    first, second = (call[0] for call in model.calls)
    assert isinstance(first, SystemMessage) and first is second
    assert first.content == [{"type": "text", "text": load_prompt().body, "cache_control": {"type": "ephemeral"}}]
    assert sum(isinstance(message, SystemMessage) for message in model.calls[1]) == 1


def test_calls_up_to_the_limit_run_and_the_next_one_does_not() -> None:
    limits = SqlLimits(max_calls=3)
    agent, model, tool = agent_with([ai_sql(f"SELECT {n}") for n in range(1, 5)], limits=limits)
    run = agent.ask(QUESTION)

    assert run.outcome is Outcome.CALL_LIMIT and run.answer is None
    assert tool.queries == ["SELECT 1", "SELECT 2", "SELECT 3"]  # 네 번째는 실행하지 않았다
    assert len(model.calls) == 4  # 한도를 넘는 요청을 받은 뒤 모델을 다시 부르지 않는다
    assert "한도 3번" in run.detail
    last = run.messages[-1]
    assert isinstance(last, ToolMessage) and last.status == "error" and last.artifact is None
    assert len(run.sql_results) == 3


def test_answer_on_the_last_allowed_call_is_still_an_answer() -> None:
    limits = SqlLimits(max_calls=2)
    agent, _model, _tool = agent_with([ai_sql("SELECT 1"), ai_sql("SELECT 2"), ai_answer()], limits=limits)
    assert agent.ask(QUESTION).outcome is Outcome.ANSWER


def test_several_calls_in_one_response_run_in_order() -> None:
    agent, _model, tool = agent_with([ai_sql("SELECT 1", "SELECT 2", "SELECT 3"), ai_answer()])
    run = agent.ask(QUESTION)
    assert tool.queries == ["SELECT 1", "SELECT 2", "SELECT 3"]
    results = [message for message in run.messages if isinstance(message, ToolMessage)]
    assert [message.tool_call_id for message in results] == ["toolu_fake_01", "toolu_fake_02", "toolu_fake_03"]
    assert len(run.sql_results) == 3


def test_response_that_would_pass_the_limit_runs_none_of_its_calls() -> None:
    limits = SqlLimits(max_calls=3)
    agent, _model, tool = agent_with([ai_sql("SELECT 1", "SELECT 2"), ai_sql("SELECT 3", "SELECT 4")], limits=limits)
    run = agent.ask(QUESTION)
    assert run.outcome is Outcome.CALL_LIMIT
    assert tool.queries == ["SELECT 1", "SELECT 2"]  # 둘째 응답의 호출은 하나도 실행하지 않았다
    unanswered = run.messages[-2:]
    assert [message.tool_call_id for message in unanswered] == ["toolu_fake_01", "toolu_fake_02"]
    assert all(message.status == "error" for message in unanswered)


@pytest.mark.parametrize("reason", ["max_tokens", "schema_enforcement_failed", "refusal", "end_turn", None])
def test_tool_calls_are_run_only_when_the_stop_reason_is_tool_use(reason: str | None) -> None:
    agent, model, tool = agent_with([ai_sql("SELECT 1", stop_reason=reason)])
    run = agent.ask(QUESTION)
    assert tool.queries == []
    assert run.outcome is not Outcome.ANSWER and len(model.calls) == 1


def test_malformed_tool_call_is_not_run_but_counts() -> None:
    wrong_args = AIMessage(
        content=[],
        tool_calls=[{"name": TOOL_NAME, "args": {"sql": "SELECT 1"}, "id": "toolu_fake_01", "type": "tool_call"}],
        response_metadata={"stop_reason": "tool_use", "usage": fake_usage()},
    )
    wrong_name = AIMessage(
        content=[],
        tool_calls=[{"name": "other_tool", "args": {"query": "SELECT 1"}, "id": "toolu_fake_02", "type": "tool_call"}],
        response_metadata={"stop_reason": "tool_use", "usage": fake_usage()},
    )
    agent, _model, tool = agent_with([wrong_args, wrong_name, ai_answer()], limits=SqlLimits(max_calls=2))
    run = agent.ask(QUESTION)
    assert tool.queries == []
    assert run.outcome is Outcome.ANSWER
    assert [message.status for message in run.messages if isinstance(message, ToolMessage)] == ["error", "error"]
    assert len(run.sql_results) == 2  # 한도에는 든다


@pytest.mark.parametrize(
    ("reply", "outcome", "detail"),
    [
        (ai_empty("refusal", stop_details={"type": "refusal", "category": "cyber"}), Outcome.REFUSAL, "분류: cyber"),
        (ai_empty("refusal"), Outcome.REFUSAL, "분류 없음"),
        (ai_text('{"status": "answ', "max_tokens"), Outcome.TRUNCATED, "max_tokens"),
        (ai_empty("schema_enforcement_failed"), Outcome.SCHEMA_FAILED, "다시 보내지 않았습니다"),
        (ai_text('{"status": "answ', "schema_enforcement_failed"), Outcome.SCHEMA_FAILED, "스키마"),
        (ai_text("답은 3건입니다."), Outcome.BAD_FORMAT, "JSON으로 읽을 수 없습니다"),
        (ai_empty("end_turn"), Outcome.BAD_FORMAT, "글(text 블록)이 없습니다"),
        (ai_text("x", "pause_turn"), Outcome.OTHER_STOP, "pause_turn"),
        (ai_text("x", None), Outcome.OTHER_STOP, "None"),
    ],
)
def test_runs_that_do_not_end_in_an_answer_are_classified(reply: AIMessage, outcome: Outcome, detail: str) -> None:
    agent, model, _tool = agent_with([reply])
    run = agent.ask(QUESTION)
    assert run.outcome is outcome and run.answer is None
    assert detail in run.detail
    assert len(model.calls) == 1  # 어느 경우에도 다시 보내지 않는다


def test_valid_json_is_not_read_as_an_answer_unless_the_turn_ended() -> None:
    """잘린 응답이 우연히 온전한 JSON이어도 답으로 읽지 않는다."""
    agent, _model, _tool = agent_with([ai_text(ai_answer().content[-1]["text"], "max_tokens")])
    assert agent.ask(QUESTION).outcome is Outcome.TRUNCATED


def test_api_failure_ends_the_run_as_an_error_and_keeps_what_was_spent() -> None:
    failure = anthropic.APIConnectionError(request=httpx2.Request("POST", "https://api.anthropic.com/v1/messages"))
    agent, _model, _tool = agent_with([ai_sql("SELECT 1", usage=fake_usage(500, 40)), failure])
    run = agent.ask(QUESTION)
    assert run.outcome is Outcome.ERROR and "APIConnectionError" in run.detail
    assert run.usage == Usage(requests=1, input_tokens=500, output_tokens=40)
    assert len(run.sql_results) == 1 and run.stop_reason == "tool_use"


def test_api_failure_on_the_first_request() -> None:
    failure = anthropic.APIConnectionError(request=httpx2.Request("POST", "https://api.anthropic.com/v1/messages"))
    agent, _model, _tool = agent_with([failure])
    run = agent.ask(QUESTION)
    assert run.outcome is Outcome.ERROR
    assert (run.usage, run.model, run.stop_reason) == (Usage(), None, None)
    assert len(run.messages) == 1


def test_errors_that_are_not_api_failures_are_not_swallowed() -> None:
    agent, _model, _tool = agent_with([RuntimeError("코드의 버그")])
    with pytest.raises(RuntimeError, match="코드의 버그"):
        agent.ask(QUESTION)


def test_usage_is_summed_over_requests() -> None:
    replies = [
        ai_sql("SELECT 1", usage=fake_usage(20, 30, written=4000)),
        ai_sql("SELECT 2", usage=fake_usage(60, 35, read=4000)),
        ai_text(ai_answer().content[-1]["text"], usage=fake_usage(90, 120, read=4000)),
    ]
    agent, _model, _tool = agent_with(replies)
    assert agent.ask(QUESTION).usage == Usage(
        requests=3,
        input_tokens=170,
        output_tokens=185,
        cache_creation_input_tokens=4000,
        cache_read_input_tokens=8000,
    )


def test_each_question_starts_from_nothing() -> None:
    agent, model, _tool = agent_with([ai_sql("SELECT 1"), ai_answer(), ai_answer()])
    agent.ask("첫 질문")
    second = agent.ask("둘째 질문")
    assert [message.content for message in model.calls[2][1:]] == ["둘째 질문"]
    assert len(second.messages) == 2 and second.sql_results == ()


def test_final_text_reads_the_last_text_block() -> None:
    message = AIMessage(
        content=[
            {"type": "text", "text": "앞의 글"},
            {"type": "thinking", "thinking": "", "signature": "sig-fake"},
            {"type": "text", "text": "마지막 글"},
        ]
    )
    assert final_text(message) == "마지막 글"
    assert final_text(AIMessage(content="글자 하나로 온 내용")) == "글자 하나로 온 내용"


def test_every_outcome_has_a_label() -> None:
    assert set(OUTCOME_LABELS) == set(Outcome)


def longest_run(max_calls: int) -> tuple[Agent, FakeSqlTool]:
    """가장 긴 정상 흐름: 한도만큼 실행한 뒤 한 번 더 부르려다 멈춘다."""
    agent, _model, tool = agent_with(
        [ai_sql(f"SELECT {n}") for n in range(max_calls + 1)], limits=SqlLimits(max_calls=max_calls)
    )
    return agent, tool


@pytest.mark.parametrize("max_calls", [1, 3, 6])
def test_step_limit_fits_the_longest_run_exactly(max_calls: int, monkeypatch: pytest.MonkeyPatch) -> None:
    assert recursion_limit(max_calls) == 2 * max_calls + 3
    agent, _tool = longest_run(max_calls)
    assert agent.ask(QUESTION).outcome is Outcome.CALL_LIMIT

    # 하나만 작아도 가장 긴 흐름이 끝나지 못한다. 그러니 이 상한에는 여유가 없고, 흐름이 한 단계라도 길어지면 걸린다.
    monkeypatch.setattr(graph, "recursion_limit", lambda calls: 2 * calls + 2)
    agent, _tool = longest_run(max_calls)
    with pytest.raises(GraphRecursionError):
        agent.ask(QUESTION)


def test_tracing_is_off_inside_a_run_even_if_the_environment_turns_it_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    monkeypatch.setenv("LANGCHAIN_TRACING_V2", "true")
    assert langsmith_utils.tracing_is_enabled()  # 환경 변수만으로는 켜진다

    seen: list[bool] = []

    class Watching(ScriptedModel):
        def invoke(self, messages, config=None, **kwargs):
            seen.append(bool(langsmith_utils.tracing_is_enabled()))
            return super().invoke(messages, config, **kwargs)

    Agent(Watching([ai_sql("SELECT 1"), ai_answer()]), FakeSqlTool()).ask(QUESTION)
    assert seen == [False, False]
