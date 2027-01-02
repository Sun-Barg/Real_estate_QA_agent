"""두 방법의 차이: 순열 검정, Holm 보정, 부트스트랩 구간, v1.0에 붙일 방법(v0.4 결정 8).

같은 문항을 두 방법이 찾은 결과를 짝지어 문항마다의 recall@10을 견준다. 표본은 문항이다.

- 순열 검정: 두 방법이 다르지 않다면 문항마다의 차이는 부호가 어느 쪽이든 똑같이 나올 수 있다. 부호를 뒤집는 모든 경우
  가운데 차이의 합이 본 것만큼 또는 그보다 0에서 먼 경우의 몫이 p다(양쪽 검정). 차이가 있는 문항이 n개면 2의 n제곱
  가지인데, 합이 같은 경우를 묶으면 다 셀 수 있다. 무작위로 뽑아 어림하지 않으므로 되풀이 수와 씨앗이 없고, 같은
  순위에서는 언제나 같은 p가 나온다.
- Holm 보정: 판정이 둘이라 차이가 없는데도 하나쯤 걸릴 확률이 0.05보다 커진다. 작은 p에는 2를, 큰 p에는 1을 곱하고, 뒤의
  것이 앞의 것보다 작아지지 않게 한다. 이렇게 보정한 p가 0.05보다 작으면 차이가 있다고 본다.
- 구간: 문항을 그 수만큼 복원 추출해 평균의 차이를 다시 내는 일을 되풀이한 부트스트랩의 백분위 구간(95%)이다. 씨앗을
  굳혀 두어 같은 순위에서는 언제나 같은 구간이 나온다. 차이의 크기를 읽는 데 쓰고 판정에는 쓰지 않는다. 둘을 함께 보는
  데 대한 보정도 하지 않은 구간이다.
"""

from __future__ import annotations

import math
import random
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction

from . import EMBEDDING, HYBRID, KEYWORD, method_name
from .metrics import MAIN_CUTOFF, Graded, mean_ndcg, mean_recall

# 보정한 p의 문턱(이보다 작아야 한다), 부트스트랩을 되풀이하는 횟수와 씨앗, 구간의 양 끝에서 버리는 몫
ALPHA = Fraction(5, 100)
RESAMPLES = 10_000
SEED = 20270102
TAIL = Fraction(25, 1000)

# 하이브리드와 견줄 쪽: 키워드와 임베딩 가운데 dev에서 나았던 방법(better_single). 평가 계획을 굳힐 때 여기에 적는다.
# 비어 있으면 시험의 판정을 내지 않는다. 시험 결과를 본 뒤에 고르는 일이 없게 하려는 것이다.
HYBRID_BASELINE: str | None = None


@dataclass(frozen=True)
class Gap:
    """두 방법의 recall@10이 얼마나 다른지. 판정하지 않는 견줌에서는 이것만 적는다."""

    base: str
    new: str
    mean: Fraction  # 평균의 차이(new - base)
    higher: int  # new가 더 높은 문항의 수
    lower: int  # new가 더 낮은 문항의 수


@dataclass(frozen=True)
class Judged:
    """판정하기로 한 견줌 하나."""

    gap: Gap
    interval: tuple[Fraction, Fraction]
    p: Fraction
    adjusted: Fraction  # Holm 방법으로 보정한 p

    @property
    def new_is_higher(self) -> bool:
        return self.adjusted < ALPHA and self.gap.mean > 0

    @property
    def verdict(self) -> str:
        if self.adjusted >= ALPHA:
            return "차이를 가리지 못했다"
        return f"{method_name(self.gap.new if self.gap.mean > 0 else self.gap.base)} 쪽이 높다"


def differences(base: Sequence[Graded], new: Sequence[Graded]) -> list[Fraction]:
    """문항마다의 recall@10의 차이(new - base)."""
    found = []
    for ours, theirs in zip(base, new, strict=True):
        if ours.question.id != theirs.question.id:
            raise ValueError(f"문항의 차례가 다릅니다: {ours.question.id}와 {theirs.question.id}")
        found.append(theirs.recall(MAIN_CUTOFF) - ours.recall(MAIN_CUTOFF))
    return found


def _whole(values: Sequence[Fraction]) -> tuple[list[int], int]:
    """(공통분모를 곱해 정수로 바꾼 값들, 공통분모). 정답이 여럿인 문항의 차이는 1/3 같은 분수다. 정수로 더해야 같은
    합을 같다고 가릴 수 있고 셈의 오차가 없다."""
    scale = math.lcm(*(value.denominator for value in values))
    return [int(value * scale) for value in values], scale


def permutation_test(values: Sequence[Fraction]) -> Fraction:
    """양쪽 순열 검정의 p. 차이의 부호를 뒤집는 모든 경우에서 합의 절댓값이 본 것 이상인 경우의 몫이다."""
    steps = [step for step in _whole(values)[0] if step]  # 차이가 없는 문항은 뒤집어도 합이 그대로라 몫을 바꾸지 않는다
    ways = Counter({0: 1})  # 앞에서부터 부호를 정해 가며 센, 합마다의 가짓수
    for step in steps:
        following: Counter[int] = Counter()
        for total, number in ways.items():
            following[total + step] += number
            following[total - step] += number
        ways = following
    seen = abs(sum(steps))
    return Fraction(sum(number for total, number in ways.items() if abs(total) >= seen), 2 ** len(steps))


def holm(p_values: Sequence[Fraction]) -> list[Fraction]:
    """Holm 방법으로 보정한 p들. 준 차례대로 돌려준다."""
    adjusted = list(p_values)
    largest = Fraction(0)
    order = sorted(range(len(p_values)), key=lambda index: p_values[index])
    for left, index in zip(range(len(order), 0, -1), order, strict=True):  # 작은 p부터, 남은 검정의 수를 곱한다
        largest = max(largest, min(Fraction(1), left * p_values[index]))
        adjusted[index] = largest
    return adjusted


def bootstrap_interval(
    values: Sequence[Fraction], *, resamples: int = RESAMPLES, seed: int = SEED
) -> tuple[Fraction, Fraction]:
    """차이의 평균의 95% 구간(백분위 방법). 문항을 그 수만큼 복원 추출해 평균을 다시 내는 일을 resamples번 한다.

    난수는 random()만 쓴다. Python이 판이 바뀌어도 같은 씨앗에서 같은 값을 내기로 한 것이 이 함수뿐이다.
    """
    steps, scale = _whole(values)
    size = len(steps)
    draw = random.Random(seed).random
    totals = sorted(sum(steps[int(draw() * size)] for _ in range(size)) for _ in range(resamples))
    cut = int(resamples * TAIL)  # 양 끝에서 이만큼씩 버린다
    return Fraction(totals[cut], size * scale), Fraction(totals[-1 - cut], size * scale)


def gap(graded: Mapping[str, Sequence[Graded]], base: str, new: str) -> Gap:
    found = differences(graded[base], graded[new])
    return Gap(
        base=base,
        new=new,
        mean=sum(found, Fraction(0)) / len(found),
        higher=sum(value > 0 for value in found),
        lower=sum(value < 0 for value in found),
    )


def better_single(graded: Mapping[str, Sequence[Graded]]) -> str:
    """키워드와 임베딩 가운데 recall@10이 높은 쪽. 같으면 nDCG@10이 높은 쪽이고, 그것도 같으면 키워드다.

    dev에서 하이브리드와 견줄 쪽을 정할 때와, 시험에서 v1.0에 붙일 방법을 정할 때 같은 규칙을 쓴다. 끝까지 같으면
    키워드로 하는 것은 모델을 불러오지 않아도 되기 때문이다.
    """
    return max(
        (KEYWORD, EMBEDDING), key=lambda name: (mean_recall(graded[name]), mean_ndcg(graded[name]), name == KEYWORD)
    )


def judge(
    graded: Mapping[str, Sequence[Graded]], baseline: str, *, resamples: int = RESAMPLES
) -> tuple[Judged, Judged]:
    """판정 둘(v0.4 결정 8): 임베딩과 키워드, 하이브리드와 baseline(키워드와 임베딩 가운데 dev에서 나았던 쪽)."""
    if baseline not in (KEYWORD, EMBEDDING):
        raise ValueError(f"하이브리드는 키워드나 임베딩과 견줍니다: {baseline!r}")
    planned = ((KEYWORD, EMBEDDING), (baseline, HYBRID))
    values = [differences(graded[base], graded[new]) for base, new in planned]
    p_values = [permutation_test(found) for found in values]
    first, second = (
        Judged(gap(graded, base, new), bootstrap_interval(found, resamples=resamples), p, adjusted)
        for (base, new), found, p, adjusted in zip(planned, values, p_values, holm(p_values), strict=True)
    )
    return first, second


def method_for_v1(hybrid: Judged, graded: Mapping[str, Sequence[Graded]]) -> str:
    """v1.0에 붙일 방법(v0.4 결정 8). 하이브리드가 둘째 판정에서 유의하게 높고 시험의 recall@10도 셋 가운데 가장 높으면
    하이브리드, 아니면 키워드와 임베딩 가운데 시험의 recall@10이 높은 쪽이다.

    둘째 판정은 dev에서 나았던 쪽하고만 한다. 시험에서 키워드와 임베딩의 앞뒤가 바뀌면 하이브리드가 그쪽보다 유의하게
    높으면서 나머지 한쪽보다는 높지 않을 수 있다. 검색 둘을 모두 돌리는 방법이라 그때는 고르지 않는다.
    """
    single = better_single(graded)
    highest = mean_recall(graded[HYBRID]) > mean_recall(graded[single])
    return HYBRID if hybrid.new_is_higher and highest else single
