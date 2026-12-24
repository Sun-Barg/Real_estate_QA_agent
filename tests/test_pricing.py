"""비용 계산 시험. 기대하는 값은 가격표(2026-12-24에 읽음)를 보고 손으로 셈한 것이다."""

from __future__ import annotations

from decimal import Decimal

import pytest
from fake_model import fake_usage

from real_estate_qa_agent.errors import AgentSetupError
from real_estate_qa_agent.model import DEFAULT_MODEL
from real_estate_qa_agent.pricing import PRICES, cost_usd, price_of

OPUS, SONNET, HAIKU = "claude-opus-5-6", "claude-sonnet-5-6", "claude-haiku-5-5"
MILLION = 1_000_000


@pytest.mark.parametrize(
    ("usage", "dollars"),
    [
        (fake_usage(MILLION, 0), "4"),
        (fake_usage(0, MILLION), "20"),
        (fake_usage(0, 0, written=MILLION), "5"),
        (fake_usage(0, 0, read=MILLION), "0.2"),
        # 100×4 + 20×20 + 3,000×5 + 5,000×0.2 = 16,800 (100만분의 1달러)
        (fake_usage(100, 20, written=3_000, read=5_000), "0.0168"),
        (fake_usage(0, 0), "0"),
    ],
)
def test_opus_cost_is_each_kind_of_token_times_its_price(usage: dict, dollars: str) -> None:
    assert cost_usd(OPUS, usage) == Decimal(dollars)


@pytest.mark.parametrize(
    ("usage", "dollars"),
    [
        (fake_usage(MILLION, 0), "2"),
        (fake_usage(0, MILLION), "10"),
        (fake_usage(0, 0, written=MILLION), "2.5"),
        (fake_usage(0, 0, read=MILLION), "0.1"),
        # 100×2 + 20×10 + 3,000×2.5 + 5,000×0.1 = 8,400 (100만분의 1달러)
        (fake_usage(100, 20, written=3_000, read=5_000), "0.0084"),
    ],
)
def test_sonnet_cost_is_each_kind_of_token_times_its_price(usage: dict, dollars: str) -> None:
    assert cost_usd(SONNET, usage) == Decimal(dollars)


def test_cache_tokens_may_be_absent_or_null() -> None:
    assert cost_usd(OPUS, {"input_tokens": 100, "output_tokens": 20}) == Decimal("0.0008")
    empty = {"cache_creation_input_tokens": None, "cache_read_input_tokens": None}
    assert cost_usd(OPUS, {"input_tokens": 100, "output_tokens": 20, **empty}) == Decimal("0.0008")


@pytest.mark.parametrize(
    ("usage", "dollars"),
    [
        (fake_usage(100_000, 1_000), "0.0105"),  # 100,000×0.10 + 1,000×0.50
        (fake_usage(100_001, 1_000), "0.0525005"),  # 100,001×0.50 + 1,000×2.50
        # 길이는 캐시에 쓴 토큰과 읽은 토큰까지 더해 본다. 모두 더하면 100,001이다.
        (fake_usage(1, 0, written=50_000, read=50_000), "0.0337505"),  # 1×0.50 + 50,000×0.625 + 50,000×0.05
        (fake_usage(0, 0, written=50_000, read=50_000), "0.00675"),  # 50,000×0.125 + 50,000×0.01
    ],
)
def test_haiku_price_depends_on_the_length_of_the_prompt(usage: dict, dollars: str) -> None:
    assert cost_usd(HAIKU, usage) == Decimal(dollars)


@pytest.mark.parametrize(("where", "dollars"), [("us", "4.4"), ("global", "4"), (None, "4")])
def test_requests_kept_in_the_us_cost_a_tenth_more(where: str | None, dollars: str) -> None:
    assert cost_usd(OPUS, {**fake_usage(MILLION, 0), "inference_geo": where}) == Decimal(dollars)


def test_model_without_a_price_is_refused() -> None:
    with pytest.raises(AgentSetupError, match="claude-unknown-9의 가격이 가격표"):
        price_of("claude-unknown-9")
    assert DEFAULT_MODEL in PRICES
