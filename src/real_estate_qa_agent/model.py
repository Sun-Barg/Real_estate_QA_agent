"""모델 설정(v0.2 결정 2, 13). Claude API를 langchain-anthropic의 ChatAnthropic으로 부른다.

보내는 것과 보내지 않는 것을 여기 한 곳에서 정한다. tests/test_model.py가 실제 요청 본문을 가짜 전송 계층으로
받아 아래와 같은지 확인한다(설치본 langchain-anthropic 1.9.2, anthropic 2.24.0, 2026-12-22).

- 모델: claude-opus-5-6(작성자가 2026-12-22에 정함). 이름은 요청에 적은 그대로 가고, 응답이 알려 준 이름을
  실행 기록에 남긴다.
- effort는 medium으로 적어 보낸다. 이 모델의 기본값도 medium이지만, 기본값이 바뀌어도 조건이 같게 하려는 것이다.
  ChatAnthropic의 effort(reasoning_effort) 인자가 아니라 output_config로 준다. 그 인자로 주면 설치본이 아는
  모델 이름에서는 thinking 설정(adaptive, display summarized)이 함께 붙어 나갔다(claude-opus-5-5로 봄. 설치본이
  모르는 claude-opus-5-6에서는 붙지 않았다). 결정 2는 thinking 설정을 보내지 않는 것이고, 모델 이름에 따라
  요청이 달라지지 않게 한다.
- max_tokens는 8,192다. 적지 않으면 설치본이 모델 이름을 보고 고른 값이 간다(이 이름으로는 4,096,
  claude-opus-5-5로는 128,000이 갔다).
- 보내지 않는 것: thinking, temperature 같은 표본 추출 값, tool_choice, fallbacks. 이 모델은 thinking을 끌 수
  없고 표본 추출 값과 강제 tool_choice를 400으로 거절한다. fallbacks를 켜면 거절된 요청이 다른 모델의 답으로
  바뀌어, 한 모델의 결과를 재는 평가가 섞인다. 거절은 실패 유형으로 따로 센다.
- 답의 모양은 output_config.format의 JSON 스키마로, 도구 입력은 strict로 지키게 한다.
- 시스템 프롬프트에는 캐시 표시를 단다. 질문이 달라도 도구 정의와 시스템 프롬프트는 같으므로 그 앞부분이
  캐시에서 읽힌다.
- 주소는 https://api.anthropic.com으로 적어 준다. 적지 않으면 설치본이 환경 변수(ANTHROPIC_BASE_URL 등)를
  읽어 다른 주소로 보낼 수 있고, 그 요청에 키가 실린다.
- 키는 load_settings()가 .env나 환경 변수의 ANTHROPIC_API_KEY에서 읽은 값을 인자로 받는다. 설치본은 이 값을
  Authorization 머리에만 싣는다(주소와 본문에는 없다).

- 요청의 시간 제한은 10분이다. 적지 않으면 설치본이 '제한 없음'(None)을 SDK에 넘겨 SDK의 기본값 10분까지 꺼지고,
  응답이 오지 않는 요청을 끝없이 기다린다(가짜 전송 계층으로 봄).

API 오류는 SDK가 두 번까지 다시 보낸다(시간 초과와 연결 오류, 408, 409, 429, 5xx. SDK의 기본값을 적어 둔 것이다).
그래도 실패하면 graph.py가 그 질문을 '오류'로 끝낸다.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Protocol

from langchain_anthropic import ChatAnthropic
from langchain_core.messages import AIMessage, AnyMessage, SystemMessage

from .answer import ANSWER_SCHEMA
from .errors import AgentSetupError
from .prompt import SystemPrompt
from .sqltool import SqlLimits, tool_spec

DEFAULT_MODEL = "claude-opus-5-6"
EFFORT = "medium"
# 결정 2의 출발값. 생각에 쓴 토큰도 이 안에서 나간다. dev 문항에서 잘림(stop_reason max_tokens)이 보이면 올린다.
MAX_TOKENS = 8_192
MAX_RETRIES = 2
TIMEOUT_S = 600.0
API_BASE_URL = "https://api.anthropic.com"


class ChatModel(Protocol):
    """그래프가 쓰는 모델의 모양: 메시지 목록을 받아 AIMessage 하나를 돌려준다.

    langchain의 모델이 이 모양이고, 그것을 감싼 계량기(meter.Meter)와 테스트의 가짜 모델도 이 모양이다.
    """

    def invoke(self, messages: Sequence[AnyMessage], /) -> AIMessage: ...


def build_model(
    api_key: str | None,
    *,
    limits: SqlLimits,
    model: str = DEFAULT_MODEL,
    http_client: Any = None,
) -> ChatModel:
    """run_sql 도구와 답의 스키마를 묶은 모델을 만든다. 이 함수는 네트워크에 나가지 않는다.

    http_client는 테스트가 가짜 전송 계층을 끼울 때만 준다.
    """
    if not api_key:
        raise AgentSetupError("ANTHROPIC_API_KEY가 없습니다. .env에 적어 주세요.")
    chat = ChatAnthropic(
        model=model,
        api_key=api_key,
        base_url=API_BASE_URL,
        max_tokens=MAX_TOKENS,
        max_retries=MAX_RETRIES,
        timeout=TIMEOUT_S,
        output_config={"effort": EFFORT},
        http_client=http_client,
    )
    return chat.bind_tools(
        [tool_spec(limits)],
        output_config={"format": {"type": "json_schema", "schema": ANSWER_SCHEMA}},
    )


def system_message(prompt: SystemPrompt) -> SystemMessage:
    """시스템 프롬프트 메시지. 캐시 표시를 달아, 이 블록까지(도구 정의와 시스템 프롬프트)가 캐시에 들어간다."""
    return SystemMessage(content=[{"type": "text", "text": prompt.body, "cache_control": {"type": "ephemeral"}}])
