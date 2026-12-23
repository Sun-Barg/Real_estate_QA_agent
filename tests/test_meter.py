"""계량기 시험: 모델 요청마다 남는 것과, 실패한 요청을 다루는 것."""

from __future__ import annotations

from decimal import Decimal

import anthropic
import httpx2
import pytest
from fake_model import (
    FAKE_MODEL_NAME,
    FakeClaudeApi,
    ScriptedModel,
    ai_answer,
    ai_sql,
    api_message,
    api_text,
    fake_usage,
)
from fakes import FAKE_MODEL_KEY
from langchain_core.messages import HumanMessage

from real_estate_qa_agent import meter as meter_module
from real_estate_qa_agent.errors import AgentSetupError
from real_estate_qa_agent.meter import CallFailure, Meter
from real_estate_qa_agent.model import DEFAULT_MODEL, build_model
from real_estate_qa_agent.sqltool import SqlLimits

MESSAGES = [HumanMessage("질문")]


def clock(monkeypatch: pytest.MonkeyPatch, *times: float) -> None:
    ticks = iter(times)
    monkeypatch.setattr(meter_module.time, "perf_counter", lambda: next(ticks))


def test_each_request_leaves_its_time_tokens_and_cost(monkeypatch: pytest.MonkeyPatch) -> None:
    first, second = ai_sql("SELECT 1", usage=fake_usage(100, 20, written=3_000)), ai_answer()
    model = ScriptedModel([first, second])
    meter = Meter(model, DEFAULT_MODEL)
    clock(monkeypatch, 10.0, 12.5, 20.0, 21.0)
    assert meter.invoke(MESSAGES) is first and meter.invoke(MESSAGES) is second
    assert model.calls == [MESSAGES, MESSAGES]  # 메시지는 그대로 넘긴다
    one, two = meter.calls
    assert (one.elapsed_s, one.stop_reason, one.model, one.error) == (2.5, "tool_use", FAKE_MODEL_NAME, None)
    assert one.usage == fake_usage(100, 20, written=3_000)
    assert one.cost_usd == Decimal("0.0158")  # 100×4 + 20×20 + 3,000×5
    assert (two.elapsed_s, two.stop_reason, two.cost_usd) == (1.0, "end_turn", Decimal("0.0008"))
    assert meter.spent_usd == Decimal("0.0166")


def test_model_that_answers_under_another_name_is_reported() -> None:
    meter = Meter(ScriptedModel([ai_answer()]), DEFAULT_MODEL)
    assert meter.other_models == []
    meter.invoke(MESSAGES)
    assert meter.other_models == [FAKE_MODEL_NAME]


def test_model_without_a_price_is_refused_before_any_call() -> None:
    with pytest.raises(AgentSetupError, match="가격표"):
        Meter(ScriptedModel([]), "claude-unknown-9")


def meter_of(api: FakeClaudeApi) -> Meter:
    """실제 ChatAnthropic을 감싼 계량기. 가짜인 것은 HTTP 전송 계층뿐이다."""
    client = anthropic.DefaultHttpxClient(transport=api.transport())
    return Meter(build_model(FAKE_MODEL_KEY, limits=SqlLimits(), http_client=client), DEFAULT_MODEL)


def test_message_id_of_the_reply_is_kept() -> None:
    """요청 하나하나를 가리키는 번호다. 기록은 다시 만들 수 없으므로 처음부터 남긴다."""
    meter = meter_of(FakeClaudeApi([api_message([api_text("답")], "end_turn") | {"id": "msg_fake_77"}]))
    meter.invoke(MESSAGES)
    assert meter.calls[0].message_id == "msg_fake_77"


def api_error(status: int, kind: str, message: str, details: dict | None = None) -> CallFailure:
    """설치본의 SDK가 이 오류 응답을 읽었을 때 계량기에 남는 것."""
    error = {"type": kind, "message": message, **({"details": details} if details else {})}
    api = FakeClaudeApi(
        [
            httpx2.Response(
                status,
                json={"type": "error", "error": error},
                headers={"retry-after-ms": "1", "request-id": f"req_fake_{number}"},
            )
            for number in (1, 2, 3)
        ]
    )
    meter = meter_of(api)
    with pytest.raises(anthropic.APIError):
        meter.invoke(MESSAGES)
    (call,) = meter.calls  # SDK가 안에서 다시 보낸 것까지 한 요청이다
    assert (call.cost_usd, call.usage, call.model, call.message_id) == (0, None, None, None)
    assert call.error.request_id == f"req_fake_{len(api.requests)}"  # 다시 보냈으면 마지막 응답의 번호다
    return call.error


@pytest.mark.parametrize(
    ("status", "kind", "message", "details"),
    [
        (400, "invalid_request_error", "You have reached your specified workspace API usage limits.", None),
        (402, "billing_error", "가짜 결제 오류", None),
        (429, "rate_limit_error", "가짜 한도 오류", {"error_code": "enforced_spend_limit_reached"}),
        (529, "overloaded_error", "가짜 과부하", None),
    ],
)
def test_failed_request_keeps_what_the_api_said(status: int, kind: str, message: str, details: dict | None) -> None:
    failure = api_error(status, kind, message, details)
    code = details["error_code"] if details else None
    assert (failure.status, failure.type, failure.code, failure.message) == (status, kind, code, message)


def test_connection_failure_has_no_status() -> None:
    def refuse(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("가짜 연결 오류", request=request)

    client = anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(refuse))
    chat = anthropic.Anthropic(api_key=FAKE_MODEL_KEY, http_client=client, max_retries=0)

    class Direct:
        def invoke(self, messages: object, /) -> object:
            return chat.messages.create(model=DEFAULT_MODEL, max_tokens=1, messages=[{"role": "user", "content": "?"}])

    meter = Meter(Direct(), DEFAULT_MODEL)
    with pytest.raises(anthropic.APIConnectionError):
        meter.invoke(MESSAGES)
    failure = meter.calls[0].error
    assert (failure.name, failure.status, failure.type, failure.code) == ("APIConnectionError", None, None, None)
    assert failure.request_id is None


def test_request_cut_off_by_the_user_is_kept_too() -> None:
    class Interrupted:
        def invoke(self, messages: object, /) -> object:
            raise KeyboardInterrupt

    meter = Meter(Interrupted(), DEFAULT_MODEL)
    with pytest.raises(KeyboardInterrupt):
        meter.invoke(MESSAGES)
    assert [call.error.name for call in meter.calls] == ["KeyboardInterrupt"]
    assert meter.other_models == []
