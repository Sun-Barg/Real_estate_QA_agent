"""모델을 감싸 요청마다 걸린 시간, 토큰, 비용, 오류를 적는 계량기(v0.2 결정 10, 11).

그래프는 이 계량기를 모델로 알고 부른다. 세는 일을 그래프의 상태에 넣지 않고 바깥에서 감싼 것은, 실행이 도중에
끊겨도(DB 연결이 끊김, Ctrl+C, 코드의 버그) 그때까지 쓴 것이 부른 쪽에 남게 하려는 것이다. 그래프가 돌려주는
AgentRun은 끝까지 돈 실행에만 있다.
"""

from __future__ import annotations

import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from langchain_core.messages import AIMessage, AnyMessage

from .model import ChatModel
from .pricing import cost_usd, price_of


@dataclass(frozen=True)
class CallFailure:
    """응답을 받지 못한 요청의 오류. API 오류면 SDK가 다시 보낸 뒤에도 실패한 것이고, Ctrl+C로 끊은 것도 있다."""

    name: str  # 예외 이름
    status: int | None  # HTTP 상태. 연결 오류와 시간 초과에는 없다
    type: str | None  # 응답 본문의 error.type
    code: str | None  # 응답 본문의 error.details.error_code
    message: str
    request_id: str | None = None  # 오류 응답의 request-id. 다시 보냈으면 마지막 응답의 것이고, 응답이 없으면 없다

    @classmethod
    def of(cls, exc: BaseException) -> CallFailure:
        return cls(
            name=type(exc).__name__,
            status=getattr(exc, "status_code", None),
            type=getattr(exc, "type", None),
            code=getattr(exc, "error_code", None),
            message=getattr(exc, "api_message", None) or str(exc),
            request_id=getattr(exc, "request_id", None),
        )


@dataclass(frozen=True)
class ModelCall:
    """모델 요청 하나. SDK가 안에서 다시 보낸 것은 한 요청으로 세고, 그 시간도 elapsed_s에 들어 있다."""

    elapsed_s: float
    cost_usd: Decimal
    model: str | None = None  # 응답이 알려 준 모델 이름
    stop_reason: str | None = None
    usage: Mapping[str, Any] | None = None  # API가 준 그대로
    error: CallFailure | None = None
    message_id: str | None = None  # 메시지 번호(msg_로 시작). 응답의 request-id는 langchain-anthropic이 넘겨주지 않는다


class Meter:
    """모델 하나를 감싼다. 요청이 끝날 때마다 calls에 하나씩 더한다. calls를 비우는 것은 부르는 쪽이 한다."""

    def __init__(self, model: ChatModel, name: str) -> None:
        price_of(name)  # 가격을 모르는 모델이면 부르기 전에 멈춘다
        self.name = name  # 요청하는 모델 이름. 비용은 이 모델의 가격으로 센다
        self.calls: list[ModelCall] = []
        self._model = model

    @property
    def spent_usd(self) -> Decimal:
        return sum((call.cost_usd for call in self.calls), Decimal(0))

    @property
    def other_models(self) -> list[str]:
        """요청한 것과 다른 이름으로 답한 모델."""
        return sorted({str(call.model) for call in self.calls if call.error is None} - {self.name})

    def invoke(self, messages: Sequence[AnyMessage], /) -> AIMessage:
        started = time.perf_counter()
        try:
            reply = self._model.invoke(messages)
        except BaseException as exc:
            # 요금이 나오지 않은 것으로 센다. 기다리다 끊은 요청은 실제로는 요금이 붙었을 수 있다(pricing.py).
            self.calls.append(ModelCall(time.perf_counter() - started, Decimal(0), error=CallFailure.of(exc)))
            raise
        elapsed_s = time.perf_counter() - started
        told = reply.response_metadata
        self.calls.append(
            ModelCall(
                elapsed_s=elapsed_s,
                cost_usd=cost_usd(self.name, told["usage"]),
                model=told.get("model"),
                stop_reason=told.get("stop_reason"),
                usage=told["usage"],
                message_id=told.get("id"),
            )
        )
        return reply
