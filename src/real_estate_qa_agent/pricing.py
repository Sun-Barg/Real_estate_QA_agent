"""모델 가격표와 비용 계산(v0.2 결정 10).

가격은 공식 가격표(https://platform.claude.com/docs/en/about-claude/pricing)를 PRICES_READ_ON에 읽고 옮겼다.
표에 없는 모델은 부르기 전에 멈춘다. 가격을 모르는 호출을 0달러로 세면 비용 상한이 뜻을 잃는다.

usage는 API가 응답마다 준 것을 그대로 받는다. 그 안의 input_tokens에는 캐시에 쓴 토큰과 캐시에서 읽은 토큰이 들어
있지 않으므로 셋을 따로 곱해 더한다. langchain이 셈해 주는 usage_metadata의 input_tokens는 셋을 합친 값이라 쓰지
않는다(그대로 곱하면 캐시에서 읽은 토큰을 스무 배로 센다).

여기서 센 값은 청구서가 아니다. 시간 제한에 걸려 끊은 요청에 요금이 붙는지는 문서에서 찾지 못했고, 붙는다면 실제
청구가 이 값보다 크다. 시범 실행(2026-12-23)의 토큰 수와 비용은 Console에서 본 것과 어긋나지 않았다.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from .errors import AgentSetupError

PRICES_READ_ON = "2026-12-24"
_MILLION = 1_000_000
# 추론 지역이 미국으로 묶인 요청에는 모든 토큰 값이 1.1배다. 이 코드는 지역을 정해 보내지 않지만, 워크스페이스의
# 기본값이 미국이면 붙을 수 있어 응답이 알려 준 지역을 본다.
_US_ONLY = Decimal("1.1")


@dataclass(frozen=True)
class Price:
    """100만 토큰당 달러."""

    input: Decimal
    cache_write: Decimal  # 5분 캐시. 1시간 캐시는 쓰지 않는다(model.system_message)
    cache_read: Decimal
    output: Decimal


@dataclass(frozen=True)
class ModelPrice:
    base: Price
    # 프롬프트(입력 + 캐시에 씀 + 캐시에서 읽음)가 이 토큰 수를 넘는 요청에 쓰는 가격. 없으면 길이를 보지 않는다.
    long_over: int | None = None
    long: Price | None = None


def _price(*per_million: str) -> Price:
    return Price(*(Decimal(value) for value in per_million))


PRICES: dict[str, ModelPrice] = {
    "claude-opus-5-6": ModelPrice(_price("4", "5", "0.20", "20")),
    # 시험 세트를 함께 돌리는 둘째 모델(2026-12-24에 정한 것 6, docs/evaluation_v0.2.md)
    "claude-sonnet-5-6": ModelPrice(_price("2", "2.50", "0.10", "10")),
    # v0.2에서는 돌리지 않는다. 긴 프롬프트에 다른 값이 붙는 모델이라 그 셈과 시험을 남겨 둔다.
    "claude-haiku-5-5": ModelPrice(
        _price("0.10", "0.125", "0.01", "0.50"),
        long_over=100_000,
        long=_price("0.50", "0.625", "0.05", "2.50"),
    ),
}


def price_of(model: str) -> ModelPrice:
    try:
        return PRICES[model]
    except KeyError:
        raise AgentSetupError(
            f"{model}의 가격이 가격표(pricing.py, {PRICES_READ_ON}에 확인)에 없습니다. "
            "비용을 셀 수 없어 부르지 않습니다."
        ) from None


def cost_usd(model: str, usage: Mapping[str, Any]) -> Decimal:
    """요청 하나의 비용. usage는 응답의 usage 그대로다."""
    prices = price_of(model)
    fresh, output = usage["input_tokens"], usage["output_tokens"]
    written = usage.get("cache_creation_input_tokens") or 0
    read = usage.get("cache_read_input_tokens") or 0
    price = prices.base
    if prices.long is not None and fresh + written + read > prices.long_over:
        price = prices.long
    cost = (
        fresh * price.input + written * price.cache_write + read * price.cache_read + output * price.output
    ) / _MILLION
    return cost * _US_ONLY if usage.get("inference_geo") == "us" else cost
