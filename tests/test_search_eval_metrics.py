"""검색의 지표: recall@k와 nDCG@10. 기대하는 값은 손으로 셈한 것이다."""

from __future__ import annotations

from fractions import Fraction

import pytest
from fake_search import OTHERS, article, question, ranking

from real_estate_qa_agent.search_eval import metrics
from real_estate_qa_agent.search_eval.metrics import Graded, grade, grade_all, mean_ndcg, mean_recall
from real_estate_qa_agent.search_eval.rankings import Ranking, arrange
from real_estate_qa_agent.search_questions.spec import SearchQuestion

ONE = question(1, "1:7")
THREE = question(2, "1:7", "1:3-2", "2:10")


def recalls(graded: Graded) -> list[Fraction]:
    return [graded.recall(cutoff) for cutoff in metrics.CUTOFFS]


def test_decided_metrics() -> None:
    """v0.4 결정 8. 주 지표는 recall@10이고 나머지는 함께 적기만 한다."""
    assert metrics.CUTOFFS == (1, 3, 5, 10, 20)
    assert (metrics.MAIN_CUTOFF, metrics.NDCG_CUTOFF) == (10, 10)


@pytest.mark.parametrize(
    ("place", "found_at", "ndcg"),
    [
        (1, (1, 1, 1, 1, 1), 1.0),
        (2, (0, 1, 1, 1, 1), 0.6309),  # 1 / log2(3)
        (3, (0, 1, 1, 1, 1), 0.5),  # 1 / log2(4)
        (4, (0, 0, 1, 1, 1), 0.4307),
        (5, (0, 0, 1, 1, 1), 0.3869),
        (6, (0, 0, 0, 1, 1), 0.3562),
        (7, (0, 0, 0, 1, 1), 1 / 3),  # 1 / log2(8)
        (10, (0, 0, 0, 1, 1), 0.2891),
        (11, (0, 0, 0, 0, 1), 0.0),
        (20, (0, 0, 0, 0, 1), 0.0),
    ],
)
def test_one_answer_at_each_place(place: int, found_at: tuple[int, ...], ndcg: float) -> None:
    graded = grade(ONE, ranking(ONE, "keyword", {place: "1:7"}))
    assert graded.ranks == (place,)
    assert recalls(graded) == [Fraction(number) for number in found_at]
    assert graded.ndcg == pytest.approx(ndcg, abs=5e-5)


def test_answer_outside_the_ranking_is_not_found() -> None:
    graded = grade(ONE, ranking(ONE, "keyword"))
    assert graded.ranks == (None,) and recalls(graded) == [0, 0, 0, 0, 0] and graded.ndcg == 0


def test_empty_ranking_finds_nothing() -> None:
    graded = grade(THREE, Ranking.of(THREE.id, "keyword", []))
    assert graded.ranks == (None, None, None) and recalls(graded) == [0, 0, 0, 0, 0] and graded.ndcg == 0


def test_found_answers_are_divided_by_the_number_of_answers() -> None:
    """정답 셋 가운데 하나는 4번째, 하나는 12번째에 있고 하나는 없다."""
    graded = grade(THREE, ranking(THREE, "keyword", {12: "1:7", 4: "2:10"}))
    assert graded.ranks == (12, None, 4)  # 정답을 적은 차례대로다
    assert [graded.found(cutoff) for cutoff in metrics.CUTOFFS] == [0, 0, 1, 1, 2]
    assert recalls(graded) == [0, 0, Fraction(1, 3), Fraction(1, 3), Fraction(2, 3)]
    # 1 / log2(5) = 0.43068을, 정답 셋이 1 ~ 3번째에 있을 때의 1 + 0.63093 + 0.5로 나눈다. 12번째는 세지 않는다.
    assert graded.ndcg == pytest.approx(0.43068 / 2.13093, abs=1e-5)


def test_more_answers_than_places() -> None:
    """정답이 셋이면 recall@1은 가장 높아도 1/3이다. nDCG는 그래도 1이 될 수 있다."""
    graded = grade(THREE, ranking(THREE, "keyword", {1: "1:3-2", 2: "2:10", 3: "1:7"}))
    assert recalls(graded) == [Fraction(1, 3), 1, 1, 1, 1] and graded.ndcg == 1
    many = question(3, *(f"1:{number}" for number in range(1, 13)))  # 정답 열둘
    full = grade(many, ranking(many, "keyword", {place: f"1:{place}" for place in range(1, 13)}))
    assert recalls(full) == [Fraction(1, 12), Fraction(3, 12), Fraction(5, 12), Fraction(10, 12), 1]
    assert full.ndcg == 1  # 위 10개를 모두 정답으로 채웠다


def test_same_number_in_another_law_is_not_the_answer() -> None:
    """제7조는 어느 법에나 있다. 법령ID까지 같아야 정답이다. 가지번호도 본다."""
    graded = grade(ONE, ranking(ONE, "keyword", {1: "2:7", 2: "1:7-2", 3: "1:70"}))
    assert graded.ranks == (None,)


def test_ranking_of_another_question_is_refused() -> None:
    with pytest.raises(ValueError, match="다른 문항의 순위"):
        grade(ONE, ranking(THREE, "keyword"))


def grade_both(places: dict[int, str], other: dict[int, str]) -> list[Graded]:
    return [grade(ONE, ranking(ONE, "keyword", places)), grade(THREE, ranking(THREE, "keyword", other))]


def test_mean_weighs_every_question_the_same() -> None:
    """정답 하나를 찾은 문항과 셋 가운데 하나를 찾은 문항의 평균은 (1 + 1/3) / 2다. 정답 넷 가운데 둘(1/2)이 아니다."""
    graded = grade_both({10: "1:7"}, {1: "1:7"})
    assert mean_recall(graded) == Fraction(2, 3)
    assert mean_recall(graded, 5) == Fraction(1, 6)
    assert mean_ndcg(graded) == pytest.approx((0.28906 + 1 / 2.13093) / 2, abs=1e-5)


def test_equal_scores_are_equal_whatever_the_order_of_the_questions() -> None:
    """문항의 차례를 바꿔 더해도 같은 값이다. 같은 점수를 가려 정하는 규칙이 더하는 차례에 따라 달라지지 않는다."""
    asked = [question(number, "1:7", "2:1", "2:2") for number in range(1, 8)]
    places = [{1: "1:7"}, {2: "2:1", 5: "2:2"}, {10: "1:7"}, {3: "1:7", 4: "2:1", 9: "2:2"}, {7: "2:2"}, {6: "1:7"}, {}]
    graded = [grade(one, ranking(one, "keyword", place)) for one, place in zip(asked, places, strict=True)]
    for shift in range(len(graded)):
        moved = graded[shift:] + graded[:shift]
        assert mean_ndcg(moved) == mean_ndcg(graded) and mean_recall(moved) == mean_recall(graded)


def test_every_method_is_graded_question_by_question() -> None:
    questions: list[SearchQuestion] = [THREE, ONE]
    rankings = [
        ranking(ONE, "embedding", {1: "1:7"}),
        ranking(THREE, "keyword", {2: "1:7"}),
        ranking(ONE, "keyword", {3: "1:7"}),
        ranking(THREE, "embedding", {4: "2:10"}),
    ]
    graded = grade_all(questions, arrange(rankings, questions))
    assert {method: [(item.question.id, item.ranks) for item in ours] for method, ours in graded.items()} == {
        "embedding": [("easylaw-2", (None, None, 4)), ("easylaw-1", (1,))],
        "keyword": [("easylaw-2", (2, None, None)), ("easylaw-1", (3,))],
    }


def test_helpers_do_not_put_an_answer_by_accident() -> None:
    """빈자리를 채우는 조문은 어느 가짜 질문의 정답도 아니다."""
    assert not {article("1:7"), article("1:3-2"), article("2:10")} & set(OTHERS)
