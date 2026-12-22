"""에이전트 테스트용 가짜 모델, 가짜 SQL 도구, 가짜 Claude API.

세 층을 따로 흉내 낸다.

- ScriptedModel: 그래프가 부르는 모델 자리에 끼운다. 정해 둔 AIMessage를 차례로 돌려준다. 그래프의 길 고르기와
  멈춤 사유를 DB와 네트워크 없이 시험한다.
- FakeSqlTool: SqlTool 자리에 끼운다. 정해 둔 결과를 돌려준다.
- FakeClaudeApi: 실제 ChatAnthropic 아래의 HTTP 전송 계층에 끼운다(httpx2.MockTransport). 설치본이 실제로
  보내는 요청 본문을 본다.

응답의 모양(블록의 종류, stop_reason, usage의 항목)은 Claude API 문서(2026-12-22에 읽음)를 따르고 값은 모두 가짜다.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

import httpx2
from langchain_core.messages import AIMessage, AnyMessage

from real_estate_qa_agent.sqltool import TOOL_NAME, SqlLimits, SqlResult

FAKE_MODEL_NAME = "fake-model-for-tests"


def fake_usage(input_tokens: int = 100, output_tokens: int = 20, *, written: int = 0, read: int = 0) -> dict[str, Any]:
    """API가 응답마다 주는 usage. input_tokens에는 캐시 토큰이 들어 있지 않다."""
    return {
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "cache_creation_input_tokens": written,
        "cache_read_input_tokens": read,
    }


def answer_json(**overrides: Any) -> str:
    """정한 모양에 맞는 답 JSON. 값을 주면 그 키만 바꾸고, 키에 ...(Ellipsis)를 주면 그 키를 뺀다."""
    payload: dict[str, Any] = {
        "status": "answered",
        "sql": 'SELECT count(*) AS "거래 건수" FROM apt_trade_not_cancelled',
        "columns": ["거래 건수"],
        "rows": [[3]],
        "answer_text": "해제된 거래를 뺀 거래는 3건입니다.",
    }
    payload.update(overrides)
    return json.dumps({key: value for key, value in payload.items() if value is not ...}, ensure_ascii=False)


# ---- ScriptedModel이 돌려주는 메시지(langchain의 AIMessage)


def _metadata(stop_reason: str | None, usage: dict[str, Any] | None, stop_details: dict[str, Any] | None) -> dict:
    return {
        "stop_reason": stop_reason,
        "stop_details": stop_details,
        "model": FAKE_MODEL_NAME,
        "usage": fake_usage() if usage is None else usage,
    }


def ai_sql(*queries: str, stop_reason: str = "tool_use", usage: dict[str, Any] | None = None) -> AIMessage:
    """run_sql 호출을 요청하는 응답. 쿼리를 여럿 주면 한 응답에 호출이 여럿이다."""
    calls = [
        {"name": TOOL_NAME, "args": {"query": query}, "id": f"toolu_fake_{number:02d}", "type": "tool_call"}
        for number, query in enumerate(queries, start=1)
    ]
    content: list[dict[str, Any]] = [{"type": "thinking", "thinking": "", "signature": "sig-fake"}]
    content += [{"type": "tool_use", "id": c["id"], "name": c["name"], "input": c["args"]} for c in calls]
    return AIMessage(content=content, tool_calls=calls, response_metadata=_metadata(stop_reason, usage, None))


def ai_text(
    text: str,
    stop_reason: str | None = "end_turn",
    *,
    usage: dict[str, Any] | None = None,
    stop_details: dict[str, Any] | None = None,
) -> AIMessage:
    """글로 끝나는 응답. 생각 블록 뒤에 text 블록 하나가 온다."""
    content = [{"type": "thinking", "thinking": "", "signature": "sig-fake"}, {"type": "text", "text": text}]
    return AIMessage(content=content, response_metadata=_metadata(stop_reason, usage, stop_details))


def ai_answer(**overrides: Any) -> AIMessage:
    return ai_text(answer_json(**overrides))


def ai_empty(stop_reason: str, *, stop_details: dict[str, Any] | None = None) -> AIMessage:
    """내용 없이 끝난 응답(거절 등)."""
    return AIMessage(content=[], response_metadata=_metadata(stop_reason, None, stop_details))


class ScriptedModel:
    """정해 둔 응답을 차례로 돌려주는 가짜 모델. 받은 메시지 목록을 calls에 남긴다.

    응답 자리에 예외를 두면 그 차례에 그 예외를 낸다.
    """

    def __init__(self, replies: Sequence[AIMessage | Exception]) -> None:
        self.replies = list(replies)
        self.calls: list[list[AnyMessage]] = []

    def invoke(self, messages: Sequence[AnyMessage], config: Any = None, **kwargs: Any) -> AIMessage:
        self.calls.append(list(messages))
        if not self.replies:
            raise AssertionError("정해 둔 것보다 모델을 많이 불렀습니다")
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


class FakeSqlTool:
    """SqlTool 자리에 끼우는 가짜. 받은 쿼리를 queries에 남기고 정해 둔 결과를 돌려준다."""

    def __init__(self, limits: SqlLimits | None = None, results: Sequence[SqlResult] = ()) -> None:
        self.limits = limits or SqlLimits()
        self.results = list(results)
        self.queries: list[str] = []

    def run(self, query: str) -> SqlResult:
        self.queries.append(query)
        if self.results:
            return self.results.pop(0)
        return SqlResult(query=query, columns=("n",), rows=((len(self.queries),),))


# ---- FakeClaudeApi가 돌려주는 응답(Messages API의 JSON)


def api_thinking(signature: str = "sig-fake-1") -> dict[str, Any]:
    """생각 블록. 생각의 글은 기본 설정에서 비어 오고 서명만 온다."""
    return {"type": "thinking", "thinking": "", "signature": signature}


def api_tool_use(query: str, call_id: str = "toolu_fake_01") -> dict[str, Any]:
    return {
        "type": "tool_use",
        "id": call_id,
        "name": TOOL_NAME,
        "input": {"query": query},
        "caller": {"type": "direct"},
    }


def api_text(text: str) -> dict[str, Any]:
    return {"type": "text", "text": text, "citations": None}


def api_message(
    content: list[dict[str, Any]],
    stop_reason: str,
    *,
    usage: dict[str, Any] | None = None,
    stop_details: dict[str, Any] | None = None,
    model: str = FAKE_MODEL_NAME,
) -> dict[str, Any]:
    return {
        "id": "msg_fake_01",
        "type": "message",
        "role": "assistant",
        "model": model,
        "content": content,
        "stop_reason": stop_reason,
        "stop_sequence": None,
        "stop_details": stop_details,
        "usage": fake_usage() if usage is None else usage,
    }


class FakeClaudeApi:
    """httpx2.MockTransport에 넘기는 처리기. 요청을 기록하고 정해 둔 응답을 차례로 돌려준다."""

    def __init__(self, responses: Sequence[dict[str, Any] | httpx2.Response]) -> None:
        self.responses = list(responses)
        self.requests: list[httpx2.Request] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        if not self.responses:
            raise AssertionError("정해 둔 것보다 API를 많이 불렀습니다")
        response = self.responses.pop(0)
        if isinstance(response, httpx2.Response):
            return response
        return httpx2.Response(200, json=response)

    @property
    def bodies(self) -> list[dict[str, Any]]:
        """보낸 요청의 본문들."""
        return [json.loads(request.content) for request in self.requests]

    def transport(self) -> httpx2.MockTransport:
        return httpx2.MockTransport(self)
