"""두 방법의 차이: 순열 검정, Holm 보정, 부트스트랩 구간, 판정, v1.0에 붙일 방법.

기대하는 값은 손으로 셈했거나, 모든 경우를 하나씩 늘어놓는 것처럼 다른 방법으로 다시 셈한 것이다.
"""

from __future__ import annotations

import itertools
import math
import random
from collections.abc import Sequence
from fractions import Fraction

import pytest
from fake_search import question, ranking

from real_estate_qa_agent.evaluate.paired import sign_test
from real_estate_qa_agent.search_eval import EMBEDDING, HYBRID, KEYWORD, RRF, compare
from real_estate_qa_agent.search_eval.compare import (
    Gap,
    better_single,
    bootstrap_interval,
    differences,
    gap,
    holm,
    judge,
    method_for_v1,
    permutation_test,
)
from real_estate_qa_agent.search_eval.metrics import Graded, grade

HALF, THIRD = Fraction(1, 2), Fraction(1, 3)


def fractions(*values: int | Fraction) -> list[Fraction]:
    return [Fraction(value) for value in values]


# ---- 순열 검정


@pytest.mark.parametrize(
    ("values", "p"),
    [
        # 부호 넷의 16가지 가운데 합이 4인 것 1, 2인 것 4, 0인 것 6, -2인 것 4, -4인 것 1. 본 것은 2다
        (fractions(1, 1, 1, -1), Fraction(10, 16)),
        # 8가지의 합은 2, 1, 1, 0, 0, -1, -1, -2다. 본 것은 2와 1과 0이다
        (fractions(1, HALF, HALF), Fraction(2, 8)),
        (fractions(1, HALF, -HALF), Fraction(6, 8)),
        (fractions(-1, HALF, HALF), Fraction(1)),
        # 여섯 모두 같은 쪽이면 64가지 가운데 둘뿐이다
        (fractions(1, 1, 1, 1, 1, 1), Fraction(2, 64)),
        (fractions(THIRD), Fraction(1)),
        (fractions(0, 0, 0), Fraction(1)),
    ],
)
def test_permutation_test_by_hand(values: list[Fraction], p: Fraction) -> None:
    assert permutation_test(values) == p
    assert permutation_test([-value for value in values]) == p  # 양쪽 검정이라 어느 쪽이 높은지는 p를 바꾸지 않는다
    assert permutation_test([*values, Fraction(0), Fraction(0)]) == p  # 차이가 없는 문항도 바꾸지 않는다


def test_permutation_test_counts_every_way_to_flip_the_signs() -> None:
    """부호를 뒤집는 경우를 하나씩 모두 늘어놓고 센 값과 같다. 정답이 하나에서 다섯까지인 문항의 차이를 섞는다."""
    draw = random.Random(7)
    sizes = [Fraction(top, bottom) for bottom in range(1, 6) for top in range(-bottom, bottom + 1)]
    for count in (1, 2, 3, 5, 8, 11):
        for _ in range(6):
            values = [draw.choice(sizes) for _ in range(count)]
            sums = [
                abs(sum(sign * value for sign, value in zip(signs, values, strict=True)))
                for signs in itertools.product((1, -1), repeat=count)
            ]
            expected = Fraction(sum(total >= abs(sum(values)) for total in sums), len(sums))
            assert permutation_test(values) == expected


@pytest.mark.parametrize(("more", "fewer"), [(30, 8), (22, 15), (8, 1), (7, 1), (6, 0), (1, 8), (0, 0), (4, 4)])
def test_permutation_test_is_the_sign_test_when_every_question_has_one_answer(more: int, fewer: int) -> None:
    """정답이 하나씩이면 차이는 1, 0, -1뿐이다. 그때 순열 검정은 한쪽만 찾은 문항으로 하는 부호 검정과 같다."""
    values = [Fraction(1)] * more + [Fraction(-1)] * fewer + [Fraction(0)] * 20
    assert permutation_test(values) == sign_test(more, fewer)


# ---- Holm 보정


@pytest.mark.parametrize(
    ("p_values", "adjusted"),
    [
        ((0.01, 0.04), (0.02, 0.04)),
        ((0.04, 0.01), (0.04, 0.02)),  # 준 차례대로 돌려준다
        ((0.03, 0.04), (0.06, 0.06)),  # 큰 p가 작은 p보다 작아지지 않게 한다
        ((0.03, 0.03), (0.06, 0.06)),
        ((0.6, 0.7), (1, 1)),
        ((0.01,), (0.01,)),
        ((0.03, 0.01, 0.02), (0.04, 0.03, 0.04)),
    ],
)
def test_holm_by_hand(p_values: Sequence[float], adjusted: Sequence[float]) -> None:
    def exact(values: Sequence[float]) -> list[Fraction]:
        return [Fraction(str(value)) for value in values]

    assert holm(exact(p_values)) == exact(adjusted)


def test_holm_decides_as_the_stepwise_procedure_does() -> None:
    """교과서의 절차와 같은 판정을 낸다: 작은 p를 0.025와 견주고, 그것이 작을 때만 큰 p를 0.05와 견준다."""
    steps = [Fraction(step, 400) for step in range(44)]
    for first, second in itertools.product(steps, repeat=2):
        smaller, larger = min(first, second), max(first, second)
        found = smaller < compare.ALPHA / 2, smaller < compare.ALPHA / 2 and larger < compare.ALPHA
        decided = sorted((value < compare.ALPHA for value in holm([first, second])), reverse=True)
        assert tuple(decided) == found


# ---- 부트스트랩 구간


def test_interval_is_read_from_resampled_questions() -> None:
    """같은 난수로 문항을 다시 뽑아 분수로 셈한 평균들에서, 아래와 위로 250개씩 버린 자리다."""
    values = fractions(1, 0, -1, HALF, THIRD, 0, 0, 1, Fraction(-2, 5))
    draw = random.Random(compare.SEED)
    means = sorted(sum(values[int(draw.random() * 9)] for _ in range(9)) / 9 for _ in range(10_000))
    assert bootstrap_interval(values) == (means[250], means[-251])
    assert bootstrap_interval(values) == bootstrap_interval(values)
    assert bootstrap_interval(values, seed=1) != bootstrap_interval(values)


def test_interval_matches_the_normal_approximation_for_many_questions() -> None:
    """150문항에서 30개가 높고 8개가 낮을 때. 평균 0.1467, 문항마다의 표준편차 0.4802, 평균의 표준오차 0.0392다."""
    values = [Fraction(1)] * 30 + [Fraction(-1)] * 8 + [Fraction(0)] * 112
    low, high = (float(edge) for edge in bootstrap_interval(values))
    assert low == pytest.approx(0.1467 - 1.96 * 0.0392, abs=0.01)
    assert high == pytest.approx(0.1467 + 1.96 * 0.0392, abs=0.01)


def test_interval_of_equal_differences_has_no_width() -> None:
    assert bootstrap_interval(fractions(THIRD, THIRD, THIRD), resamples=50) == (THIRD, THIRD)


# ---- 문항끼리 견주기

ASKED = [question(number, "1:7") for number in range(1, 11)]
TWO = question(99, "1:7", "2:1")


def found_at(places: Sequence[int | None]) -> list[Graded]:
    """정답이 하나인 질문 열 개를 찾은 결과. places는 정답이 나온 자리다."""
    return [
        grade(asked, ranking(asked, "x", {place: "1:7"} if place else {}))
        for asked, place in zip(ASKED, places, strict=True)
    ]


def hits(*places: int | None) -> list[Graded]:
    """앞의 몇 문항만 적는다. 나머지는 찾지 못한 것이다."""
    return found_at([*places, *([None] * (len(ASKED) - len(places)))])


def test_differences_are_of_recall_at_ten_question_by_question() -> None:
    base = [*hits(10, 11, 1, None), grade(TWO, ranking(TWO, "x", {3: "1:7"}))]
    new = [*hits(11, 10, 2, 20), grade(TWO, ranking(TWO, "x", {9: "2:1", 10: "1:7"}))]
    assert differences(base, new) == fractions(-1, 1, 0, 0, 0, 0, 0, 0, 0, 0, HALF)
    found = gap({"a": base, "b": new}, "a", "b")
    assert found == Gap("a", "b", HALF / 11, higher=2, lower=1)
    with pytest.raises(ValueError, match="문항의 차례가 다릅니다"):
        differences(base, new[1:] + new[:1])
    with pytest.raises(ValueError, match="shorter"):
        differences(base, new[:-1])


def test_decided_rules() -> None:
    """v0.4 결정 8과, 그 결정이 맡긴 되풀이 수와 씨앗. 시험을 돌린 뒤에는 바꾸지 않는다."""
    assert compare.ALPHA == Fraction(1, 20)
    assert (compare.RESAMPLES, compare.SEED, compare.TAIL) == (10_000, 20270102, Fraction(1, 40))


def test_two_comparisons_are_judged() -> None:
    """임베딩과 키워드, 그리고 하이브리드와 dev에서 나았던 쪽. 하이브리드와 나머지 하나는 견주지 않는다."""
    graded = {
        RRF: hits(1, 1, 1, 1, 1, 1, 1, 1, 1, 1),
        HYBRID: hits(1, 1, 1, 1, 1, 1, 1, 1, 1, None),
        EMBEDDING: hits(1, 1, 1, 1, 1, 1, 1, 1),
        KEYWORD: hits(),
    }
    first, second = judge(graded, EMBEDDING)
    assert first.gap == Gap(KEYWORD, EMBEDDING, Fraction(8, 10), higher=8, lower=0)
    assert second.gap == Gap(EMBEDDING, HYBRID, Fraction(1, 10), higher=1, lower=0)
    assert (first.p, second.p) == (Fraction(2, 2**8), 1)
    assert (first.adjusted, second.adjusted) == (Fraction(4, 2**8), 1)
    assert first.interval == bootstrap_interval(fractions(*[1] * 8, 0, 0))
    assert (first.verdict, second.verdict) == ("임베딩 쪽이 높다", "차이를 가리지 못했다")
    assert judge(graded, KEYWORD)[1].gap == Gap(KEYWORD, HYBRID, Fraction(9, 10), higher=9, lower=0)
    for other in (HYBRID, RRF, ""):
        with pytest.raises(ValueError, match="키워드나 임베딩과"):
            judge(graded, other)


def test_verdict_uses_the_adjusted_p_and_names_the_higher_side() -> None:
    """일곱이 한쪽으로 다르면 p는 1/64(0.0156)이고 둘째 판정의 p가 커도 보정하면 0.0313이다. 여섯이면 0.0313이 0.0625가 된다."""
    seven, six = hits(*[1] * 7), hits(*[1] * 6)
    assert judge({KEYWORD: hits(), EMBEDDING: seven, HYBRID: seven}, EMBEDDING)[0].verdict == "임베딩 쪽이 높다"
    assert judge({KEYWORD: seven, EMBEDDING: hits(), HYBRID: seven}, KEYWORD)[0].verdict == "키워드 쪽이 높다"
    first, second = judge({KEYWORD: hits(), EMBEDDING: six, HYBRID: six}, EMBEDDING)
    assert first.p < compare.ALPHA <= first.adjusted and first.verdict == second.verdict == "차이를 가리지 못했다"
    # 둘 다 p가 1/32이면 둘 다 1/16이 되어 가리지 못한다. 한쪽이 일곱이면 1/64가 1/32이 되고, 그다음 1/32은 그대로다.
    both = judge({KEYWORD: hits(), EMBEDDING: six, HYBRID: seven}, KEYWORD)
    assert [item.adjusted for item in both] == [Fraction(1, 32), Fraction(1, 32)]
    assert [item.verdict for item in both] == ["임베딩 쪽이 높다", "하이브리드 쪽이 높다"]


def test_verdict_is_strict_at_the_threshold(monkeypatch: pytest.MonkeyPatch) -> None:
    """보정한 p가 문턱과 꼭 같으면 가리지 못한 것이다."""
    seven = hits(*[1] * 7)
    graded = {KEYWORD: hits(), EMBEDDING: hits(), HYBRID: seven}
    monkeypatch.setattr(compare, "ALPHA", Fraction(1, 32))
    item = judge(graded, KEYWORD)[1]
    assert item.adjusted == compare.ALPHA
    assert item.verdict == "차이를 가리지 못했다" and not item.new_is_higher
    assert method_for_v1(item, graded) == KEYWORD
    monkeypatch.setattr(compare, "ALPHA", Fraction(1, 31))
    assert item.verdict == "하이브리드 쪽이 높다" and item.new_is_higher


# ---- v1.0에 붙일 방법


def chosen(keyword: list[Graded], embedding: list[Graded], hybrid: list[Graded], baseline: str) -> str:
    graded = {KEYWORD: keyword, EMBEDDING: embedding, HYBRID: hybrid}
    return method_for_v1(judge(graded, baseline, resamples=10)[1], graded)


def test_hybrid_is_chosen_only_when_it_is_significantly_higher() -> None:
    nine, eight, one = hits(*[1] * 9), hits(*[1] * 8), hits(1)
    assert chosen(hits(), one, nine, EMBEDDING) == HYBRID
    assert chosen(hits(), eight, nine, EMBEDDING) == EMBEDDING  # 높지만 유의하지 않다
    assert chosen(eight, one, nine, KEYWORD) == KEYWORD
    assert chosen(hits(), nine, one, EMBEDDING) == EMBEDDING  # 유의하게 낮다


def test_hybrid_must_also_have_the_highest_score() -> None:
    """dev에서 나았던 쪽보다 유의하게 높아도, 시험에서 앞선 나머지 한쪽보다 높지 않으면 고르지 않는다."""
    one, nine, ten = hits(1), hits(*[1] * 9), hits(*[1] * 10)
    assert chosen(one, nine, ten, KEYWORD) == HYBRID
    assert chosen(one, ten, ten, KEYWORD) == EMBEDDING  # 같으면 높은 것이 아니다
    assert chosen(one, ten, nine, KEYWORD) == EMBEDDING
    assert chosen(ten, one, nine, EMBEDDING) == KEYWORD


def test_better_of_the_two_is_chosen_by_recall_then_ndcg_then_keyword() -> None:
    """dev에서 하이브리드와 견줄 쪽을 정할 때도 이 규칙이다."""

    def better(keyword: list[Graded], embedding: list[Graded]) -> str:
        return better_single({EMBEDDING: embedding, HYBRID: hits(*[1] * 10), KEYWORD: keyword})

    assert better(hits(10, 10), hits(1)) == KEYWORD  # nDCG@10은 임베딩이 높지만 recall@10을 먼저 본다
    assert better(hits(1), hits(10, 10)) == EMBEDDING
    assert better(hits(1, 5), hits(1, 4)) == EMBEDDING and better(hits(1, 4), hits(1, 5)) == KEYWORD
    assert better(hits(1, 5), hits(5, 1)) == KEYWORD  # 둘 다 같다
    assert better(hits(1, 11), hits(1, 20)) == KEYWORD  # 11번째부터는 어느 쪽도 세지 않는다


def test_numbers_for_the_size_of_the_test() -> None:
    """문항 수를 정할 때 셈한 것(v0.4 결정 5): 150문항에서 한쪽만 찾은 비율이 20%와 5%면 가려낼 확률이 93%다.

    한쪽만 찾은 문항 수의 모든 경우를 그 확률로 더한다. 유의수준은 Holm 보정의 첫 단계인 0.025다.
    """
    size, up, down = 150, 0.20, 0.05
    told = 0.0
    for more in range(size + 1):
        for fewer in range(size + 1 - more):
            chance = math.exp(
                math.lgamma(size + 1)
                - math.lgamma(more + 1)
                - math.lgamma(fewer + 1)
                - math.lgamma(size - more - fewer + 1)
                + more * math.log(up)
                + fewer * math.log(down)
                + (size - more - fewer) * math.log(1 - up - down)
            )
            if chance > 1e-9 and more > fewer and sign_test(more, fewer) < compare.ALPHA / 2:
                told += chance
    assert told == pytest.approx(0.93, abs=0.005)
