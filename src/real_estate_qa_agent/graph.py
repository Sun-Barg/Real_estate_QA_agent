"""에이전트 그래프(v0.2 결정 1). LangGraph의 StateGraph에 노드 셋을 직접 놓는다.

    START ─▶ model ─┬─(도구 호출)──────────▶ sql ─▶ model ─▶ ...
                    ├─(한도를 넘는 도구 호출)─▶ limit ─▶ END
                    └─(그 밖)────────────────▶ END

- model: 시스템 프롬프트와 지금까지의 메시지를 보내 응답 하나를 받는다.
- sql: 응답이 요청한 run_sql 호출을 실행하고 결과를 도구 메시지로 붙인다. 실행한 호출 수를 센다.
- limit: 호출 한도(SqlLimits.max_calls)를 넘겨 부르려 하면 실행하지 않고 끝낸다(결정 3의 제한 ⑤).

질문 하나가 실행 하나다. 앞 질문의 대화를 잇지 않는다(결정 12).

미리 만들어진 에이전트(langchain의 create_agent)를 쓰지 않고 그래프를 직접 쓴 이유는 결정 1에 있다. 노드가
셋뿐이라 직접 쓰는 것이 짧고, 한도와 멈춤 사유를 어디서 가리는지가 코드에 그대로 보인다.

응답을 다루는 규칙(Claude API 문서, 2026-12-22에 읽음):

- 도구는 stop_reason이 tool_use일 때만 실행한다. 잘리거나(max_tokens) 스키마를 맞추지 못하고 끝난 응답
  (schema_enforcement_failed)에 도구 호출이 남아 있어도 실행하지 않는다.
- 답의 JSON은 stop_reason이 end_turn일 때만, 마지막 text 블록에서 읽는다.
- 받은 assistant 메시지는 고치지 않고 그대로 다음 요청에 싣고, 메시지는 뒤에 붙이기만 한다. 이 모델은 앞
  메시지가 바뀌면 요청을 400으로 거절한다(생각 블록이 그 대화에 묶여 있다).

스키마를 맞추지 못하고 끝난 응답은 다시 보내지 않고 그 질문의 결과로 남긴다(문서가 적은 복구법은 같은 요청을
다시 보내는 것이다). 얼마나 자주 나는지를 먼저 재려는 것이고, 다시 보내면 질문마다 요청 수가 달라진다.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Annotated, Any, TypedDict

import anthropic
from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, ToolMessage
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.graph.state import CompiledStateGraph
from langsmith import tracing_context

from .answer import Answer, AnswerFormatError, parse_answer
from .model import ChatModel, system_message
from .prompt import SystemPrompt, load_prompt
from .sqltool import TOOL_NAME, SqlResult, SqlTool


class Outcome(StrEnum):
    """질문 하나의 실행이 어떻게 끝났는지. 답의 옳고 그름은 여기서 가리지 않는다(채점이 한다)."""

    ANSWER = "answer"  # 정한 모양의 답이 나왔다
    ERROR = "error"  # SDK가 다시 보낸 뒤에도 API 호출이 실패했다
    REFUSAL = "refusal"  # 모델의 거절(stop_reason refusal)
    TRUNCATED = "truncated"  # max_tokens에 걸려 잘렸다
    BAD_FORMAT = "bad_format"  # 끝까지 썼는데 정한 모양이 아니다
    SCHEMA_FAILED = "schema_failed"  # 스키마를 맞추지 못하고 끝났다(stop_reason schema_enforcement_failed)
    CALL_LIMIT = "call_limit"  # SQL 호출 한도를 넘겨 부르려 했다
    OTHER_STOP = "other_stop"  # 위에 없는 stop_reason으로 끝났다


OUTCOME_LABELS: dict[Outcome, str] = {
    Outcome.ANSWER: "답",
    Outcome.ERROR: "오류",
    Outcome.REFUSAL: "모델의 거절",
    Outcome.TRUNCATED: "잘림",
    Outcome.BAD_FORMAT: "형식 깨짐",
    Outcome.SCHEMA_FAILED: "스키마 불일치로 끝남",
    Outcome.CALL_LIMIT: "호출 한도 초과",
    Outcome.OTHER_STOP: "그 밖의 멈춤",
}


class AgentState(TypedDict):
    # add_messages: 노드가 돌려준 메시지를 목록 뒤에 붙인다. 앞의 메시지는 바뀌지 않는다.
    messages: Annotated[list[AnyMessage], add_messages]
    sql_calls: int  # 실행한 run_sql 호출 수. DB가 오류를 낸 호출도 센다.
    halt: str | None  # 그래프가 스스로 멈춘 사유(Outcome 값). 모델의 응답으로 끝났으면 None.
    detail: str | None  # halt의 설명


@dataclass(frozen=True)
class Usage:
    """질문 하나에 든 토큰. API가 응답마다 알려 준 값을 더한 것이다.

    input_tokens에는 캐시에 쓰거나 캐시에서 읽은 토큰이 들어 있지 않다(API의 usage 그대로).
    """

    requests: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_creation_input_tokens: int = 0
    cache_read_input_tokens: int = 0


@dataclass(frozen=True)
class AgentRun:
    """질문 하나의 실행 기록."""

    question: str
    outcome: Outcome
    answer: Answer | None  # outcome이 ANSWER일 때만 있다
    detail: str  # 답이 아닐 때 사람이 읽을 한 줄
    messages: tuple[AnyMessage, ...]  # 질문부터 마지막 메시지까지. 시스템 프롬프트는 들어 있지 않다.
    sql_results: tuple[SqlResult, ...]  # 호출로 센 것의 결과, 실행한 순서대로
    usage: Usage
    model: str | None  # 마지막 응답이 알려 준 모델 이름
    stop_reason: str | None  # 마지막 응답의 stop_reason
    prompt_version: int
    prompt_sha256: str
    elapsed_s: float


def stop_reason(message: AIMessage) -> str | None:
    return message.response_metadata.get("stop_reason")


def final_text(message: AIMessage) -> str:
    """응답의 마지막 text 블록. 생각 블록이 앞에 있을 수 있어 마지막 것을 읽는다."""
    content = message.content
    if isinstance(content, str):
        return content
    texts = [block.get("text") for block in content if isinstance(block, dict) and block.get("type") == "text"]
    if not texts or not isinstance(texts[-1], str):
        raise AnswerFormatError("응답에 글(text 블록)이 없습니다")
    return texts[-1]


def recursion_limit(max_calls: int) -> int:
    """그래프에 주는 단계 수의 상한(LangGraph의 recursion_limit).

    sql 노드는 호출을 하나 이상 실행할 때만 돌므로 많아야 max_calls번 돌고, model은 많아야 max_calls + 1번,
    limit은 한 번 돈다. 그래서 가장 긴 정상 흐름이 2 * max_calls + 2단계다. LangGraph 1.3.5는 단계 수가 상한에
    닿을 때까지 끝나지 않으면 GraphRecursionError를 내므로, 그 흐름이 끝나려면 상한이 하나 더 커야 한다
    (재어 보니 2 * max_calls + 2를 주면 가장 긴 흐름이 오류로 끝났다. 2026-12-22, tests/test_graph.py).
    여유가 없는 값이라, 이 오류가 나면 호출 수를 세는 코드에 버그가 있는 것이다. 기본값(10,007)은 그런 버그를
    잡기에 너무 크다.
    """
    return 2 * max_calls + 3


def build_graph(model: ChatModel, tool: SqlTool, prompt: SystemPrompt) -> CompiledStateGraph:
    limits = tool.limits
    # 시스템 메시지는 한 번 만들어 모든 요청에 같은 것을 쓴다.
    system = system_message(prompt)

    def call_model(state: AgentState) -> dict[str, Any]:
        try:
            response = model.invoke([system, *state["messages"]])
        except anthropic.APIError as exc:
            # langchain-anthropic이 다시 싸서 올리는 오류도 모두 anthropic.APIError의 하위 형이다.
            return {"halt": Outcome.ERROR.value, "detail": f"{type(exc).__name__}: {exc}"}
        return {"messages": [response]}

    def run_sql(state: AgentState) -> dict[str, Any]:
        last = state["messages"][-1]
        outputs = []
        for call in last.tool_calls:
            query = call["args"].get("query") if call["name"] == TOOL_NAME else None
            if isinstance(query, str):
                result = tool.run(query)
            else:
                # strict 도구라 오지 않아야 하는 모양이다. 실행하지 않고 오류로 돌려주되 호출로는 센다.
                result = SqlResult(query="", error=f"{TOOL_NAME} 도구에 query 글자 하나를 넘겨야 한다.")
            outputs.append(
                ToolMessage(
                    content=result.to_model_text(),
                    tool_call_id=call["id"],
                    name=call["name"],
                    status="success" if result.ok else "error",
                    artifact=result,
                )
            )
        return {"messages": outputs, "sql_calls": state["sql_calls"] + len(outputs)}

    def limit_notice(state: AgentState) -> dict[str, Any]:
        last = state["messages"][-1]
        detail = (
            f"run_sql을 {state['sql_calls']}번 실행한 뒤 {len(last.tool_calls)}번을 더 부르려 해서 "
            f"한도 {limits.max_calls}번을 넘었습니다. 실행하지 않고 끝냈습니다."
        )
        # 실행하지 않은 호출에도 결과 메시지를 붙여, 기록에 남는 대화가 짝이 맞게 한다. 모델에게는 가지 않는다.
        outputs = [
            ToolMessage(content=detail, tool_call_id=call["id"], name=call["name"], status="error")
            for call in last.tool_calls
        ]
        return {"messages": outputs, "halt": Outcome.CALL_LIMIT.value, "detail": detail}

    def route(state: AgentState) -> str:
        if state["halt"] is not None:
            return END
        last = state["messages"][-1]
        if stop_reason(last) != "tool_use" or not last.tool_calls:
            return END
        # 한 응답이 여러 호출을 요청할 수 있다. 다 실행하면 한도를 넘는 응답은 하나도 실행하지 않는다.
        if state["sql_calls"] + len(last.tool_calls) > limits.max_calls:
            return "limit"
        return "sql"

    graph = StateGraph(AgentState)
    graph.add_node("model", call_model)
    graph.add_node("sql", run_sql)
    graph.add_node("limit", limit_notice)
    graph.add_edge(START, "model")
    graph.add_conditional_edges("model", route, {"sql": "sql", "limit": "limit", END: END})
    graph.add_edge("sql", "model")
    graph.add_edge("limit", END)
    return graph.compile()


def _classify(state: AgentState) -> tuple[Outcome, Answer | None, str]:
    """끝난 상태를 보고 실행의 끝난 모양, 답, 설명을 정한다."""
    if state["halt"] is not None:
        return Outcome(state["halt"]), None, state["detail"] or ""
    last = state["messages"][-1]
    reason = stop_reason(last)
    if reason == "end_turn":
        try:
            return Outcome.ANSWER, parse_answer(final_text(last)), ""
        except AnswerFormatError as exc:
            return Outcome.BAD_FORMAT, None, str(exc)
    if reason == "refusal":
        details = last.response_metadata.get("stop_details") or {}
        category = details.get("category") or "분류 없음"
        return Outcome.REFUSAL, None, f"모델이 답하기를 거절했습니다(분류: {category})."
    if reason == "max_tokens":
        return Outcome.TRUNCATED, None, "응답이 max_tokens에 걸려 잘렸습니다."
    if reason == "schema_enforcement_failed":
        return Outcome.SCHEMA_FAILED, None, "응답이 정한 스키마를 맞추지 못하고 끝났습니다. 다시 보내지 않았습니다."
    return Outcome.OTHER_STOP, None, f"처음 보는 멈춤 사유로 끝났습니다: stop_reason={reason!r}"


def _usage(messages: list[AnyMessage]) -> Usage:
    totals = dict.fromkeys(
        ("input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"), 0
    )
    requests = 0
    for message in messages:
        if not isinstance(message, AIMessage):
            continue
        requests += 1
        reported = message.response_metadata.get("usage") or {}
        for name in totals:
            totals[name] += reported.get(name) or 0
    return Usage(requests=requests, **totals)


class Agent:
    """그래프 하나를 쥐고 질문을 하나씩 실행한다. 질문끼리는 아무것도 나누지 않는다."""

    def __init__(self, model: ChatModel, tool: SqlTool, prompt: SystemPrompt | None = None) -> None:
        self.prompt = prompt or load_prompt()
        self.limits = tool.limits
        self._graph = build_graph(model, tool, self.prompt)

    def ask(self, question: str) -> AgentRun:
        started = time.perf_counter()
        start: AgentState = {"messages": [HumanMessage(question)], "sql_calls": 0, "halt": None, "detail": None}
        # LangSmith로 실행 기록을 보내지 않는다(결정 11). 환경 변수에 추적 설정이 있어도 여기서 끈다.
        with tracing_context(enabled=False):
            state = self._graph.invoke(start, config={"recursion_limit": recursion_limit(self.limits.max_calls)})
        outcome, answer, detail = _classify(state)
        messages = state["messages"]
        replies = [message for message in messages if isinstance(message, AIMessage)]
        last_reply = replies[-1] if replies else None
        return AgentRun(
            question=question,
            outcome=outcome,
            answer=answer,
            detail=detail,
            messages=tuple(messages),
            sql_results=tuple(
                message.artifact
                for message in messages
                if isinstance(message, ToolMessage) and isinstance(message.artifact, SqlResult)
            ),
            usage=_usage(messages),
            model=last_reply.response_metadata.get("model") if last_reply else None,
            stop_reason=stop_reason(last_reply) if last_reply else None,
            prompt_version=self.prompt.version,
            prompt_sha256=self.prompt.sha256,
            elapsed_s=time.perf_counter() - started,
        )
