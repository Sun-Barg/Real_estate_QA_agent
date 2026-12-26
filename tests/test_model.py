"""모델 설정 시험: 설치본이 실제로 만드는 요청을 가짜 전송 계층으로 받아 본다.

가짜인 것은 HTTP 전송 계층뿐이다(fake_model.FakeClaudeApi). 그 위의 langchain-anthropic과 anthropic SDK는
설치본 그대로 돈다. 그래서 이 시험이 보는 것은 "적은 설정이 요청에 어떻게 실리는가"와 "응답을 설치본이 어떻게
읽어 주는가"다. 실제 API가 이 요청을 받아 주는지는 이 시험으로 알 수 없다.
"""

from __future__ import annotations

from typing import Any

import anthropic
import httpx2
import pytest
from fake_model import FakeClaudeApi, answer_json, api_message, api_text, api_thinking, api_tool_use, fake_usage
from fakes import FAKE_MODEL_KEY, FAKE_OTHER_MODEL_KEY
from langchain_core.messages import AIMessage, HumanMessage

from real_estate_qa_agent import model as model_module
from real_estate_qa_agent.answer import ANSWER_SCHEMA
from real_estate_qa_agent.errors import AgentSetupError
from real_estate_qa_agent.graph import final_text
from real_estate_qa_agent.model import (
    API_BASE_URL,
    DEFAULT_MODEL,
    EFFORT,
    HEADERS_ENV,
    MAX_RETRIES,
    MAX_TOKENS,
    TIMEOUT_S,
    build_model,
    require_key,
    system_message,
)
from real_estate_qa_agent.prompt import load_prompt
from real_estate_qa_agent.sqltool import SqlLimits, tool_spec

QUESTION = "2024년 7월 종로구 거래는 몇 건인가요?"


def ask_once(api: FakeClaudeApi, *, limits: SqlLimits | None = None, **kwargs: Any) -> AIMessage:
    """질문 하나를 실제 ChatAnthropic으로 보낸다. 요청은 api가 받는다."""
    client = anthropic.DefaultHttpxClient(transport=api.transport())
    model = build_model(FAKE_MODEL_KEY, limits=limits or SqlLimits(), http_client=client, **kwargs)
    return model.invoke([system_message(load_prompt()), HumanMessage(QUESTION)])


def answer_reply() -> dict[str, Any]:
    return api_message([api_thinking(), api_text(answer_json())], "end_turn")


def error_reply(status: int, kind: str) -> httpx2.Response:
    """API의 오류 응답. retry-after-ms를 줘서 SDK가 다시 보내기 전에 1 ms만 쉬게 한다."""
    body = {"type": "error", "error": {"type": kind, "message": "가짜 오류"}, "request_id": "req_fake_01"}
    return httpx2.Response(status, json=body, headers={"retry-after-ms": "1"})


# ---- 보내는 것


def test_decided_values() -> None:
    """결정 2의 값(모델은 2026-12-22에 바뀐 것). 바꾸면 실행 조건이 바뀌므로 여기에도 적어 둔다."""
    assert (DEFAULT_MODEL, EFFORT, MAX_TOKENS, MAX_RETRIES) == ("claude-opus-5-6", "medium", 8_192, 2)
    assert (API_BASE_URL, TIMEOUT_S) == ("https://api.anthropic.com", 600.0)


def test_request_body_carries_the_decided_settings_and_nothing_else() -> None:
    api = FakeClaudeApi([answer_reply()])
    ask_once(api)
    body = api.bodies[0]
    assert body == {
        "model": "claude-opus-5-6",
        "max_tokens": 8_192,
        "output_config": {"effort": "medium", "format": {"type": "json_schema", "schema": ANSWER_SCHEMA}},
        "system": [{"type": "text", "text": load_prompt().body, "cache_control": {"type": "ephemeral"}}],
        "tools": [tool_spec(SqlLimits())],
        "messages": [{"role": "user", "content": QUESTION}],
    }
    # 위의 비교가 이미 막지만, 결정 2가 보내지 않기로 한 것을 이름으로 적어 둔다.
    for absent in ("thinking", "temperature", "top_p", "top_k", "tool_choice", "fallbacks", "stream"):
        assert absent not in body


def test_request_goes_to_the_messages_endpoint_with_the_key_in_one_header_only() -> None:
    api = FakeClaudeApi([answer_reply()])
    ask_once(api)
    request = api.requests[0]
    assert (request.method, str(request.url)) == ("POST", "https://api.anthropic.com/v1/messages")
    carrying = [name for name, value in request.headers.items() if FAKE_MODEL_KEY in value]
    assert carrying == ["authorization"]  # 설치본(anthropic 2.24.0)은 키를 이 머리에 싣는다
    assert FAKE_MODEL_KEY.encode() not in request.content
    assert "anthropic-beta" not in request.headers  # 베타 기능을 켜지 않는다


def test_request_gives_up_after_the_time_limit() -> None:
    """제한을 적지 않으면 설치본이 네 가지를 모두 None(끝없이 기다림)으로 보낸다. langchain-anthropic 1.9.2에서 봄."""
    api = FakeClaudeApi([answer_reply()])
    ask_once(api)
    assert api.requests[0].extensions["timeout"] == dict.fromkeys(("connect", "read", "write", "pool"), TIMEOUT_S)


@pytest.mark.parametrize("name", ["ANTHROPIC_BASE_URL", "ANTHROPIC_API_URL"])
def test_environment_cannot_send_the_request_elsewhere(name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(name, "https://elsewhere.invalid")
    api = FakeClaudeApi([answer_reply()])
    ask_once(api)
    assert api.requests[0].url.host == "api.anthropic.com"


def test_credentials_in_the_environment_are_not_used(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", FAKE_OTHER_MODEL_KEY)  # 다른 과제가 터미널에 넣어 둔 키
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "ENV-TOKEN-not-the-one-passed")
    api = FakeClaudeApi([answer_reply()])
    ask_once(api)
    headers = api.requests[0].headers
    assert headers["authorization"] == f"Bearer {FAKE_MODEL_KEY}"
    assert not any("ENV-" in value or FAKE_OTHER_MODEL_KEY in value for value in headers.values())


def test_limits_given_to_the_model_reach_the_tool_description() -> None:
    limits = SqlLimits(statement_timeout_ms=3_000, max_rows=7, max_calls=2)
    api = FakeClaudeApi([answer_reply()])
    ask_once(api, limits=limits)
    tool = api.bodies[0]["tools"][0]
    assert tool == tool_spec(limits)
    assert all(phrase in tool["description"] for phrase in ("3초", "7행", "2번"))


@pytest.mark.parametrize("name", ["claude-sonnet-5-6", "claude-haiku-5-5"])
def test_another_model_name_changes_only_the_model_field(name: str) -> None:
    """둘째 모델(claude-sonnet-5-6)로 돌려도 나머지 설정은 같다. claude-haiku-5-5는 설치본이 아는 이름이라 함께 본다."""
    first, second = FakeClaudeApi([answer_reply()]), FakeClaudeApi([answer_reply()])
    ask_once(first)
    ask_once(second, model=name)
    ours, other = first.bodies[0], second.bodies[0]
    assert (ours.pop("model"), other.pop("model")) == (DEFAULT_MODEL, name)
    assert ours == other


@pytest.mark.parametrize("key", [None, ""])
def test_missing_key_is_refused(key: str | None) -> None:
    with pytest.raises(AgentSetupError, match="REQA_ANTHROPIC_API_KEY가 없습니다"):
        build_model(key, limits=SqlLimits())
    with pytest.raises(AgentSetupError, match="REQA_ANTHROPIC_API_KEY가 없습니다"):
        require_key(key)


@pytest.mark.parametrize("line", [f"Authorization: Bearer {FAKE_OTHER_MODEL_KEY}", "X-Any: 1"])
def test_headers_from_the_environment_are_refused(line: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """설치본(anthropic 2.24.0)은 ANTHROPIC_CUSTOM_HEADERS의 줄을 요청 머리에 더한다. 넘긴 키가 다른 값으로 바뀌어 나간다."""
    assert require_key(FAKE_MODEL_KEY) == FAKE_MODEL_KEY
    monkeypatch.setenv(HEADERS_ENV, " ")
    assert require_key(FAKE_MODEL_KEY) == FAKE_MODEL_KEY  # 빈 값은 설치본도 쓰지 않는다
    monkeypatch.setenv(HEADERS_ENV, line)
    for build in (require_key, lambda key: build_model(key, limits=SqlLimits())):
        with pytest.raises(AgentSetupError, match="ANTHROPIC_CUSTOM_HEADERS") as caught:
            build(FAKE_MODEL_KEY)
        assert FAKE_OTHER_MODEL_KEY not in str(caught.value)  # 변수의 값은 화면에 옮기지 않는다


def test_what_the_refused_headers_would_have_done(monkeypatch: pytest.MonkeyPatch) -> None:
    """위에서 막는 까닭을 설치본으로 본다. 막지 않고 ChatAnthropic을 만들면 넘긴 키 대신 환경 변수의 값이 나간다.

    설치본을 올린 뒤 이 시험이 실패하면 SDK가 그 변수를 다르게 다루게 된 것이다. require_key의 막음을 다시 본다.
    """
    monkeypatch.setenv(HEADERS_ENV, f"Authorization: Bearer {FAKE_OTHER_MODEL_KEY}")
    monkeypatch.setattr(model_module, "require_key", lambda key: key)
    api = FakeClaudeApi([answer_reply()])
    client = anthropic.DefaultHttpxClient(transport=api.transport())
    model = build_model(FAKE_MODEL_KEY, limits=SqlLimits(), http_client=client)
    model.invoke([system_message(load_prompt()), HumanMessage(QUESTION)])
    assert api.requests[0].headers["authorization"] == f"Bearer {FAKE_OTHER_MODEL_KEY}"


def test_building_the_model_sends_nothing() -> None:
    """명령줄이 쓰는 모양(가짜 전송 계층 없이)으로 만든다. 네트워크에 나가면 conftest가 막아 실패한다."""
    build_model(FAKE_MODEL_KEY, limits=SqlLimits())


# ---- 오류와 다시 보내기


@pytest.mark.parametrize(
    ("status", "kind"),
    [
        (400, "invalid_request_error"),
        (401, "authentication_error"),
        (403, "permission_error"),
        (404, "not_found_error"),
    ],
)
def test_errors_that_will_not_go_away_are_raised_without_retry(status: int, kind: str) -> None:
    api = FakeClaudeApi([error_reply(status, kind), answer_reply()])
    with pytest.raises(anthropic.APIError) as caught:
        ask_once(api)
    assert len(api.requests) == 1
    assert FAKE_MODEL_KEY not in str(caught.value)


@pytest.mark.parametrize(("status", "kind"), [(429, "rate_limit_error"), (500, "api_error"), (529, "overloaded_error")])
def test_passing_errors_are_sent_again_twice_and_then_raised(status: int, kind: str) -> None:
    api = FakeClaudeApi([error_reply(status, kind) for _ in range(3)] + [answer_reply()])
    with pytest.raises(anthropic.APIError):
        ask_once(api)
    assert len(api.requests) == 1 + MAX_RETRIES
    assert api.bodies[0] == api.bodies[1] == api.bodies[2]  # 다시 보낸 것은 같은 요청이다


def test_a_retry_that_succeeds_gives_one_reply() -> None:
    api = FakeClaudeApi([error_reply(529, "overloaded_error"), answer_reply()])
    reply = ask_once(api)
    assert len(api.requests) == 2
    assert reply.response_metadata["stop_reason"] == "end_turn"


# ---- 받는 것: 그래프가 읽는 자리에 값이 오는지


def test_reply_metadata_that_the_graph_reads() -> None:
    usage = fake_usage(12, 34, written=5_000)
    reply = ask_once(
        FakeClaudeApi(
            [api_message([api_thinking(), api_tool_use("SELECT 1")], "tool_use", usage=usage, model="claude-opus-5-6")]
        )
    )
    meta = reply.response_metadata
    assert (meta["stop_reason"], meta["model"]) == ("tool_use", "claude-opus-5-6")
    # usage는 API가 준 그대로다. input_tokens에 캐시 토큰이 더해져 있지 않다.
    assert {name: meta["usage"][name] for name in usage} == usage
    # langchain이 따로 셈해 주는 usage_metadata는 캐시 토큰을 입력에 더한다. 그래서 그래프는 위의 것을 읽는다.
    assert reply.usage_metadata["input_tokens"] == 5_012
    assert reply.tool_calls == [
        {"name": "run_sql", "args": {"query": "SELECT 1"}, "id": "toolu_fake_01", "type": "tool_call"}
    ]


def test_refusal_reply_keeps_its_category() -> None:
    details = {"type": "refusal", "category": "cyber", "explanation": "가짜 설명"}
    reply = ask_once(FakeClaudeApi([api_message([], "refusal", stop_details=details)]))
    assert reply.response_metadata["stop_reason"] == "refusal"
    assert reply.response_metadata["stop_details"]["category"] == "cyber"
    assert reply.tool_calls == []


@pytest.mark.parametrize("reason", ["schema_enforcement_failed", "max_tokens", "pause_turn"])
def test_tool_calls_are_parsed_whatever_the_stop_reason_is(reason: str) -> None:
    """설치본은 멈춤 사유와 상관없이 tool_use 블록을 도구 호출로 읽어 준다. 실행할지는 그래프가 가린다."""
    reply = ask_once(FakeClaudeApi([api_message([api_thinking(), api_tool_use("SELECT 1")], reason)]))
    assert reply.response_metadata["stop_reason"] == reason
    assert len(reply.tool_calls) == 1


def test_answer_text_is_found_whether_content_is_a_string_or_blocks() -> None:
    alone = ask_once(FakeClaudeApi([api_message([api_text(answer_json())], "end_turn")]))
    assert alone.content == answer_json()  # text 블록 하나뿐이면 설치본이 글자 하나로 준다
    after_thinking = ask_once(FakeClaudeApi([answer_reply()]))
    assert isinstance(after_thinking.content, list)
    assert final_text(alone) == final_text(after_thinking) == answer_json()
