"""검색의 지표: recall@k와 nDCG@10(v0.4 결정 8). 주 지표는 recall@10이다.

- recall@k: 정답 조문 가운데 위 k개에 든 비율. 정답이 여럿이면 찾은 수를 정답의 수로 나눈다. 셋 가운데 둘을 찾았으면
  2/3다. 평균은 문항마다의 값을 고르게 더해 낸다. 정답이 많은 문항이 더 무겁지 않다.
- nDCG@10: 정답이 위에 있을수록 높다. i번째에 있는 정답을 1/log2(i + 1)로 세어 더하고, 정답을 모두 맨 위에 두었을 때의
  값으로 나눈다. 정답인지 아닌지만 보고, 더 맞는 정답을 따로 두지 않는다. 기관이 근거를 적을 때 경중을 적지 않았다.

정답이 k개보다 많은 문항은 recall@k가 1이 될 수 없다. 그래서 recall@1의 가장 높은 값은 1보다 작을 수 있다(summary.py가
그 값을 함께 적는다).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
from math import fsum, log2

from ..search_questions.spec import SearchQuestion
from .rankings import Ranking

CUTOFFS = (1, 3, 5, 10, 20)
MAIN_CUTOFF = 10  # 주 지표. 판정은 이것으로만 한다(compare.py)
NDCG_CUTOFF = 10


@dataclass(frozen=True)
class Graded:
    """문항 하나를 방법 하나로 찾은 결과의 채점."""

    question: SearchQuestion
    ranks: tuple[int | None, ...]  # 정답 조문마다 몇 번째에 나왔는지. 위 20개에 없으면 None. 차례는 answers와 같다

    def found(self, cutoff: int) -> int:
        """위 cutoff개에 든 정답 조문의 수."""
        return sum(rank is not None and rank <= cutoff for rank in self.ranks)

    def recall(self, cutoff: int) -> Fraction:
        return Fraction(self.found(cutoff), len(self.ranks))

    @property
    def ndcg(self) -> float:
        gained = fsum(1 / log2(rank + 1) for rank in self.ranks if rank is not None and rank <= NDCG_CUTOFF)
        best = fsum(1 / log2(rank + 1) for rank in range(1, min(len(self.ranks), NDCG_CUTOFF) + 1))
        return gained / best


def grade(question: SearchQuestion, ranking: Ranking) -> Graded:
    if ranking.question_id != question.id:
        raise ValueError(f"다른 문항의 순위입니다: {question.id}의 정답과 {ranking.question_id}의 순위")
    places = {found.article: place for place, found in enumerate(ranking.ranked, start=1)}
    return Graded(question, tuple(places.get(answer) for answer in question.answers))


def grade_all(
    questions: Sequence[SearchQuestion], rankings: Mapping[str, Sequence[Ranking]]
) -> dict[str, list[Graded]]:
    """방법마다의 채점. rankings는 rankings.arrange()가 질문 파일의 차례로 놓은 것이다."""
    return {
        method: [grade(question, ranking) for question, ranking in zip(questions, ours, strict=True)]
        for method, ours in rankings.items()
    }


def mean_recall(graded: Sequence[Graded], cutoff: int = MAIN_CUTOFF) -> Fraction:
    """문항마다의 recall을 평균한 값. 분수로 셈해 같은 점수를 같다고 가릴 수 있다."""
    return sum((item.recall(cutoff) for item in graded), Fraction(0)) / len(graded)


def mean_ndcg(graded: Sequence[Graded]) -> float:
    """문항마다의 nDCG@10을 평균한 값. fsum은 더하는 차례에 따라 달라지지 않는다."""
    return fsum(item.ndcg for item in graded) / len(graded)
