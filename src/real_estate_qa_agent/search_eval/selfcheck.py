"""가짜 순위 시험: 답을 아는 순위를 지어내 채점기를 끝까지 돌려 본다.

    정답만 위에        정답 조문이 맨 위에 모여 있다             recall@k는 있을 수 있는 가장 높은 값이고 nDCG@10은 1
    10번째부터 정답    앞의 아홉 자리가 정답이 아니다            recall@5까지 0이고 recall@10에는 정답이 하나만 든다
    11번째부터 정답    앞의 열 자리가 정답이 아니다              recall@10과 nDCG@10은 0이고 recall@20에는 모두 든다
    정답 없음          정답이 하나도 없다                        모두 0
    같은 점수          모든 조문의 점수가 같다                   조문의 차례(법령ID, 조문 번호)대로 놓은 자리
    빠진 문항          문항 하나의 줄이 없다                     채점하지 않고 멈춘다

앞의 순위들을 방법으로 삼아 판정도 해 본다(_CASES). 한쪽만 찾은 것, 두 쪽이 같은 것, 하이브리드가 더 낮은 것이다.

채점기가 틀리면 시험에서 얻은 숫자가 뜻을 잃고, 시험은 한 번뿐이다. 그래서 grade는 채점할 질문 파일로 이 시험을 먼저
하고, 하나라도 어긋나면 채점하지 않는다. 순위는 임시 파일에 썼다가 다시 읽어, 읽고 쓰는 코드까지 지나게 한다. 맞아야
하는 값은 채점기의 함수를 부르지 않고 여기에서 따로 셈한다. 채점기가 틀렸을 때 이 시험까지 함께 틀리지 않게 하려는
것이므로, 지표의 규칙을 바꾸면 두 곳을 함께 고치고 하나로 합치지 않는다.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from fractions import Fraction
from math import isclose, log
from pathlib import Path
from tempfile import TemporaryDirectory

from ..errors import EvaluateError
from ..search_questions.spec import ArticleKey, SearchQuestion
from . import EMBEDDING, HYBRID, KEYWORD
from .compare import judge, method_for_v1
from .metrics import Graded, grade_all, mean_ndcg, mean_recall
from .rankings import Ranking, arrange, dump_rankings, load_rankings

Scored = list[tuple[ArticleKey, float]]

# 정답이 아닌 조문. 법령ID가 어느 법령보다 앞서는 것과 뒤서는 것이다. 법제처의 법령ID에는 없는 값이다
_BEFORE = [ArticleKey.of("0", number) for number in range(1, 7)]
_AFTER = [ArticleKey.of("9" * 12, number) for number in range(1, 31)]


def _in_order(articles: Sequence[ArticleKey]) -> Scored:
    """준 차례대로 줄이 서도록 점수를 매긴다."""
    return [(article, float(len(articles) - at)) for at, article in enumerate(articles)]


def _from(place: int) -> Callable[[SearchQuestion], Scored]:
    """정답이 place번째부터 이어지는 순위."""
    return lambda question: _in_order([*_AFTER[: place - 1], *question.answers, *_AFTER[place - 1 :]])


def _places_from(place: int) -> Callable[[SearchQuestion], list[int]]:
    return lambda question: [place + at for at in range(len(question.answers))]


def _tied(question: SearchQuestion) -> Scored:
    return [(article, 1.0) for article in [*reversed(_AFTER), *question.answers, *_BEFORE]]


def _places_when_tied(question: SearchQuestion) -> list[int]:
    in_order = sorted((answer.law_id, answer.jo) for answer in question.answers)
    return [len(_BEFORE) + 1 + in_order.index((answer.law_id, answer.jo)) for answer in question.answers]


# 이름, 순위를 만드는 함수, 정답마다 있어야 하는 자리
_TRIALS: dict[str, tuple[Callable[[SearchQuestion], Scored], Callable[[SearchQuestion], list[int]]]] = {
    "정답만 위에": (_from(1), _places_from(1)),
    "10번째부터 정답": (_from(10), _places_from(10)),
    "11번째부터 정답": (_from(11), _places_from(11)),
    "정답 없음": (lambda question: _in_order(_AFTER), lambda question: []),
    "같은 점수": (_tied, _places_when_tied),
}
# 순위 파일에 적는 방법의 이름
_METHODS = {name: f"fake-{number}" for number, name in enumerate(_TRIALS, start=1)}


def _expected_shares(questions: Sequence[SearchQuestion], name: str, cutoff: int) -> list[Fraction]:
    """문항마다, 위 cutoff개에 있어야 하는 정답의 비율."""
    places_of = _TRIALS[name][1]
    return [
        Fraction(len([place for place in places_of(question) if place <= cutoff]), len(question.answers))
        for question in questions
    ]


def _expected_ndcg(questions: Sequence[SearchQuestion], name: str) -> float:
    def gain(places: Sequence[int]) -> float:
        return sum(log(2) / log(place + 1) for place in places if place <= 10)

    places_of = _TRIALS[name][1]
    shares = [gain(places_of(question)) / gain(range(1, len(question.answers) + 1)) for question in questions]
    return sum(shares) / len(shares)


def _wrong_scores(questions: Sequence[SearchQuestion], graded: Mapping[str, Sequence[Graded]]) -> list[str]:
    problems = []
    for name, method in _METHODS.items():
        for cutoff in (1, 3, 5, 10, 20):
            shares = _expected_shares(questions, name, cutoff)
            expected, scored = sum(shares, Fraction(0)) / len(shares), mean_recall(graded[method], cutoff)
            if scored != expected:
                problems.append(f"'{name}' 순위의 recall@{cutoff}이(가) {expected}이어야 하는데 {scored}입니다.")
        expected_ndcg, scored_ndcg = _expected_ndcg(questions, name), mean_ndcg(graded[method])
        if not isclose(scored_ndcg, expected_ndcg, abs_tol=1e-9):
            problems.append(f"'{name}' 순위의 nDCG@10이 {expected_ndcg:.6f}이어야 하는데 {scored_ndcg:.6f}입니다.")
    return problems


# 판정을 해 볼 견줌: (키워드, 임베딩, 하이브리드)로 삼을 가짜 순위, 하이브리드와 견줄 쪽, 하이브리드를 고르지 않을 때의 v1.0.
# 어느 견줌이나 모든 문항의 차이가 같은 쪽이거나 0이라 p를 안다. 넷째 것은 recall을 세는 자리가 꼭 10번째까지인지 본다.
# 9번째까지나 11번째까지 세면 차이가 달라진다. 끝의 것은 하이브리드가 견준 쪽보다 유의하게 높지만 나머지 한쪽과 같은 것이다.
_CASES: dict[str, tuple[tuple[str, str, str], str, str]] = {
    "임베딩만 낫다": (("정답 없음", "정답만 위에", "정답만 위에"), EMBEDDING, EMBEDDING),
    "하이브리드만 낫다": (("정답 없음", "정답 없음", "정답만 위에"), KEYWORD, KEYWORD),
    "키워드만 낫다": (("정답만 위에", "정답 없음", "정답 없음"), KEYWORD, KEYWORD),
    "10번째와 11번째": (("11번째부터 정답", "10번째부터 정답", "정답만 위에"), EMBEDDING, EMBEDDING),
    "가장 높지는 않다": (("정답만 위에", "정답 없음", "정답만 위에"), EMBEDDING, KEYWORD),
}


def _wrong_verdicts(questions: Sequence[SearchQuestion], graded: Mapping[str, Sequence[Graded]]) -> list[str]:
    problems = []
    for name, (trials, baseline, otherwise) in _CASES.items():
        named = dict(zip((KEYWORD, EMBEDDING, HYBRID), trials, strict=True))
        shares = {method: _expected_shares(questions, trial, 10) for method, trial in named.items()}
        ours = {method: graded[_METHODS[trial]] for method, trial in named.items()}
        judged = judge(ours, baseline, resamples=100)
        gains = [
            [after - before for before, after in zip(shares[base], shares[new], strict=True)]
            for base, new in ((KEYWORD, EMBEDDING), (baseline, HYBRID))
        ]
        # 차이가 있는 문항이 n개이고 모두 같은 쪽이면, 합이 그만큼 먼 것은 부호가 모두 같은 두 경우뿐이다
        p_values = [min(Fraction(1), Fraction(2, 2 ** sum(gain != 0 for gain in some))) for some in gains]
        smaller = min(Fraction(1), 2 * min(p_values))
        adjusted = [smaller if p == min(p_values) else max(smaller, p) for p in p_values]
        for number, (item, some, p, corrected) in enumerate(zip(judged, gains, p_values, adjusted, strict=True), 1):
            mean = sum(some, Fraction(0)) / len(some)
            wrong_interval = len(set(some)) == 1 and item.interval != (mean, mean)  # 차이가 모두 같으면 폭이 없다
            if (item.gap.mean, item.p, item.adjusted) != (mean, p, corrected) or wrong_interval:
                problems.append(
                    f"'{name}'의 {number}번 판정이 어긋났습니다: 차이 {item.gap.mean}, 구간 {item.interval}, p {item.p}, "
                    f"보정한 p {item.adjusted}."
                )
        told = adjusted[1] < Fraction(5, 100) and sum(gains[1]) > 0
        highest = sum(shares[HYBRID]) > max(sum(shares[KEYWORD]), sum(shares[EMBEDDING]))
        expected, chosen = HYBRID if told and highest else otherwise, method_for_v1(judged[1], ours)
        if chosen != expected:
            problems.append(f"'{name}'에서 v1.0에 붙일 방법이 {expected}이어야 하는데 {chosen}입니다.")
    return problems


def selfcheck(questions: Sequence[SearchQuestion]) -> list[str]:
    """가짜 순위로 채점해 어긋난 것들을 돌려준다. 비어 있으면 지난 것이다."""
    rankings = [
        Ranking.of(question.id, _METHODS[name], build(question))
        for name, (build, _) in _TRIALS.items()
        for question in questions
    ]
    with TemporaryDirectory() as folder:
        path = Path(folder) / "rankings.jsonl"
        dump_rankings(path, rankings)
        read = load_rankings(path)
    graded = grade_all(questions, arrange(read, questions))
    problems = _wrong_scores(questions, graded) + _wrong_verdicts(questions, graded)
    if len(questions) > 1:
        try:
            arrange(read[1:], questions)
        except EvaluateError:
            pass
        else:
            problems.append("문항 하나가 빠진 순위를 받았습니다.")
    return problems
