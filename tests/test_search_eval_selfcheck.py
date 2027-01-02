"""가짜 순위 시험: 맞는 채점기는 지나고, 틀린 채점기는 어느 것이든 걸린다."""

from __future__ import annotations

import random
from collections.abc import Callable, Iterable, Mapping, Sequence
from fractions import Fraction
from math import log2
from typing import Any

import pytest
from fake_search import question

from real_estate_qa_agent.search_eval import compare, rankings, selfcheck
from real_estate_qa_agent.search_eval.metrics import Graded
from real_estate_qa_agent.search_eval.rankings import Found, Ranking
from real_estate_qa_agent.search_questions.spec import SearchQuestion


def questions(count: int, seed: int = 1, most: int = 5) -> list[SearchQuestion]:
    """정답이 하나에서 most개까지인 질문들. 정답의 법령과 조문은 아무렇게나 고른다."""
    draw = random.Random(seed)
    made = []
    for number in range(1, count + 1):
        size = draw.randint(1, most)
        answers: set[str] = set()
        while len(answers) < size:
            answers.add(f"{draw.randint(1, 3)}:{draw.randint(1, 90)}" + draw.choice(["", "", "-2"]))
        in_any_order = sorted(answers, key=lambda _: draw.random())
        made.append(question(number, *in_any_order))
    return made


@pytest.mark.parametrize("count", [1, 2, 6, 7, 40, 150])
def test_grader_passes(count: int) -> None:
    for seed in (1, 2):
        assert selfcheck.selfcheck(questions(count, seed)) == []


def test_questions_with_many_answers_pass_too() -> None:
    """정답이 열 개보다 많으면 위 10개를 정답으로 채워도 recall@10이 1이 안 된다."""
    assert selfcheck.selfcheck([question(1, *(f"1:{number}" for number in range(1, 26))), question(2, "1:1")]) == []


# ---- 틀린 채점기

ASKED = questions(40)


def wrong_ranks(change: Callable[[int], int | None]) -> Callable[..., dict[str, list[Graded]]]:
    """자리를 잘못 읽는 채점기."""
    right = selfcheck.grade_all

    def grade_all(*args: Any) -> dict[str, list[Graded]]:
        return {
            method: [Graded(item.question, tuple(rank and change(rank) for rank in item.ranks)) for item in ours]
            for method, ours in right(*args).items()
        }

    return grade_all


def any_found(graded: Sequence[Graded], cutoff: int = 10) -> Fraction:
    """정답이 여럿이어도 하나만 찾으면 1로 세는 것(recall이 아니라 hit rate다)."""
    return Fraction(sum(item.found(cutoff) > 0 for item in graded), len(graded))


def pooled(graded: Sequence[Graded], cutoff: int = 10) -> Fraction:
    """문항마다 평균하지 않고 정답을 모두 합쳐 센 것."""
    return Fraction(sum(item.found(cutoff) for item in graded), sum(len(item.ranks) for item in graded))


def ndcg(gain: Callable[[int], float], cutoff: int = 10, *, ideal: bool = True) -> Callable[[Sequence[Graded]], float]:
    def mean(graded: Sequence[Graded]) -> float:
        total = 0.0
        for item in graded:
            best = sum(gain(place) for place in range(1, (min(len(item.ranks), cutoff) if ideal else cutoff) + 1))
            total += sum(gain(rank) for rank in item.ranks if rank and rank <= cutoff) / best
        return total / len(graded)

    return mean


@pytest.mark.parametrize(
    ("name", "wrong"),
    [
        ("grade_all", wrong_ranks(lambda rank: rank + 1)),
        ("grade_all", wrong_ranks(lambda rank: max(1, rank - 1))),
        ("grade_all", wrong_ranks(lambda rank: None if rank > 10 else rank)),
        ("mean_recall", any_found),
        ("mean_recall", pooled),
        ("mean_recall", lambda graded, cutoff=10: Fraction(sum(item.found(cutoff + 1) for item in graded), 99)),
        ("mean_ndcg", ndcg(lambda place: 1 / log2(place + 2))),
        ("mean_ndcg", ndcg(lambda place: 1 / place)),
        ("mean_ndcg", ndcg(lambda place: 1 / log2(place + 1), cutoff=11)),
        ("mean_ndcg", ndcg(lambda place: 1 / log2(place + 1), cutoff=9)),
        ("mean_ndcg", ndcg(lambda place: 1 / log2(place + 1), ideal=False)),
        ("mean_ndcg", lambda graded: round(ndcg(lambda place: 1 / log2(place + 1))(graded), 3)),
    ],
)
def test_wrong_metric_is_caught(name: str, wrong: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(selfcheck, name, wrong)
    problems = selfcheck.selfcheck(ASKED)
    assert problems and all("이어야 하는데" in problem or "어긋났습니다" in problem for problem in problems)


def test_right_ndcg_written_the_other_way_passes(monkeypatch: pytest.MonkeyPatch) -> None:
    """위 시험의 틀린 식들이 걸린 것이 식을 다르게 적어서가 아님을 본다."""
    monkeypatch.setattr(selfcheck, "mean_ndcg", ndcg(lambda place: 1 / log2(place + 1)))
    assert selfcheck.selfcheck(ASKED) == []


@pytest.mark.parametrize(
    "place",
    [
        lambda found: (-found.score,),  # 같은 점수를 준 차례대로 둔다
        lambda found: (-found.score, found.article.jo, found.article.law_id),
        lambda found: (-found.score, -int(found.article.law_id), found.article.jo),
        lambda found: (found.score, found.article),
    ],
)
def test_wrong_order_is_caught(place: Callable[[Found], Any], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rankings.Found, "place", property(place))
    assert selfcheck.selfcheck(ASKED)


def test_wrong_file_is_caught(monkeypatch: pytest.MonkeyPatch) -> None:
    """가짜 순위도 파일에 썼다가 읽는다. 읽고 쓰는 코드가 순위를 잃거나 바꾸면 걸린다."""

    def shortened(given: Iterable[Ranking]) -> list[Ranking]:
        return [Ranking(item.question_id, item.method, item.ranked[:10]) for item in given]

    write, read = selfcheck.dump_rankings, selfcheck.load_rankings
    monkeypatch.setattr(selfcheck, "dump_rankings", lambda path, given: write(path, shortened(given)))
    assert selfcheck.selfcheck(ASKED)
    monkeypatch.setattr(selfcheck, "dump_rankings", write)
    assert selfcheck.selfcheck(ASKED) == []
    monkeypatch.setattr(selfcheck, "load_rankings", lambda path: shortened(read(path)))
    assert selfcheck.selfcheck(ASKED)


def test_ranking_that_forgets_a_question_is_caught(monkeypatch: pytest.MonkeyPatch) -> None:
    """빠진 문항을 찾지 못한 것으로 채워 넣는 채점기."""
    right = selfcheck.arrange

    def forgiving(given: Iterable[Ranking], asked: Sequence[SearchQuestion]) -> dict[str, list[Ranking]]:
        given = list(given)
        have = {(item.method, item.question_id) for item in given}
        missing = [
            Ranking(one.id, method, ())
            for method in {item.method for item in given}
            for one in asked
            if (method, one.id) not in have
        ]
        return right([*given, *missing], asked)

    monkeypatch.setattr(selfcheck, "arrange", forgiving)
    assert selfcheck.selfcheck(ASKED) == ["문항 하나가 빠진 순위를 받았습니다."]


def no_correction(p_values: Sequence[Fraction]) -> list[Fraction]:
    return list(p_values)


def both_doubled(p_values: Sequence[Fraction]) -> list[Fraction]:
    return [2 * value for value in p_values]


@pytest.mark.parametrize(
    ("name", "wrong"),
    [
        ("holm", no_correction),
        ("holm", both_doubled),  # p가 1인 쪽이 2가 된다
        ("permutation_test", lambda values: Fraction(1, 2**40)),  # 한쪽 검정
        ("permutation_test", lambda values: Fraction(1)),
        ("differences", lambda base, new: [b.recall(10) - n.recall(10) for b, n in zip(base, new, strict=True)]),
        ("differences", lambda base, new: [n.recall(9) - b.recall(9) for b, n in zip(base, new, strict=True)]),
        ("differences", lambda base, new: [n.recall(11) - b.recall(11) for b, n in zip(base, new, strict=True)]),
        ("bootstrap_interval", lambda values, resamples: (Fraction(-1), Fraction(1))),
    ],
)
def test_wrong_verdict_is_caught(name: str, wrong: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(compare, name, wrong)
    problems = selfcheck.selfcheck(questions(40, most=3))
    assert problems and all("판정이 어긋났습니다" in problem or "v1.0에" in problem for problem in problems)


def test_hybrid_chosen_by_the_verdict_alone_is_caught(monkeypatch: pytest.MonkeyPatch) -> None:
    """유의하게 높은지만 보고 점수가 가장 높은지는 보지 않는 채점기."""

    def verdict_alone(hybrid: compare.Judged, graded: Mapping[str, Sequence[Graded]]) -> str:
        return "hybrid" if hybrid.new_is_higher else compare.better_single(graded)

    monkeypatch.setattr(selfcheck, "method_for_v1", verdict_alone)
    problems = selfcheck.selfcheck(ASKED)
    assert problems == ["'가장 높지는 않다'에서 v1.0에 붙일 방법이 keyword이어야 하는데 hybrid입니다."]


@pytest.mark.parametrize(("always", "wrong"), [("keyword", 3), ("embedding", 4), ("hybrid", 3)])
def test_wrong_choice_for_v1_is_caught(always: str, wrong: int, monkeypatch: pytest.MonkeyPatch) -> None:
    """다섯 견줌에서 골라야 하는 것은 차례로 임베딩, 하이브리드, 키워드, 하이브리드, 키워드다."""
    monkeypatch.setattr(selfcheck, "method_for_v1", lambda hybrid, graded: always)
    problems = selfcheck.selfcheck(ASKED)
    assert len(problems) == wrong and all("v1.0에 붙일 방법이" in problem for problem in problems)
