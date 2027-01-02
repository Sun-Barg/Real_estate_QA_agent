"""순위 파일: 줄을 세우는 규칙, 받지 않는 순위, 쓰고 다시 읽기, 빠진 문항에서 멈추기."""

from __future__ import annotations

import itertools
import json
import random
from pathlib import Path
from typing import Any

import pytest
from fake_search import OTHERS, article, question, ranking

from real_estate_qa_agent.errors import EvaluateError
from real_estate_qa_agent.search_eval.rankings import TOP, Found, Ranking, arrange, dump_rankings, load_rankings

ASKED = question(1, "1:7")
LINE: dict[str, Any] = {
    "question_id": "easylaw-1",
    "method": "keyword",
    "ranked": [
        {"law_id": "000001", "jo": "000700", "score": 7.25},
        {"law_id": "000001", "jo": "000302", "score": 1.5},
        {"law_id": "000002", "jo": "000100", "score": 1.5},
        {"law_id": "000001", "jo": "000100", "score": -0.25},
    ],
}


def line(**changes: Any) -> str:
    return json.dumps({**LINE, **changes}, ensure_ascii=False)


def labels(made: Ranking) -> list[str]:
    return [f"{int(found.article.law_id)}:{found.article.label}" for found in made.ranked]


# ---- 줄을 세우는 규칙


def test_higher_score_comes_first_and_ties_follow_the_order_of_the_law() -> None:
    scored = [("2:1", 1.5), ("1:10", 1.5), ("1:3-2", 1.5), ("1:3", 1.5), ("1:4", 1.5), ("2:9", 9.0), ("1:1", -3.0)]
    expected = ["2:제9조", "1:제3조", "1:제3조의2", "1:제4조", "1:제10조", "2:제1조", "1:제1조"]
    for shuffled in itertools.permutations(scored):  # 어느 차례로 주어도 같은 순위다
        assert labels(Ranking.of("easylaw-1", "keyword", [(article(a), score) for a, score in shuffled])) == expected


def test_only_the_top_twenty_are_kept() -> None:
    assert TOP == 20
    scored = [(article(f"1:{number}"), float(number)) for number in range(1, 31)]
    random.Random(1).shuffle(scored)
    assert labels(Ranking.of("easylaw-1", "keyword", scored)) == [f"1:제{number}조" for number in range(30, 10, -1)]


def test_tie_at_the_cut_is_settled_by_the_same_rule() -> None:
    """20번째와 21번째의 점수가 같으면 조문의 차례가 앞선 것이 든다."""
    scored = [(article(f"1:{number}"), 1.0) for number in range(25, 0, -1)]
    assert labels(Ranking.of("easylaw-1", "keyword", scored)) == [f"1:제{number}조" for number in range(1, 21)]


def test_nothing_found_is_an_empty_ranking() -> None:
    empty = Ranking.of("easylaw-1", "keyword", [])
    assert empty.ranked == () and json.loads(empty.to_json())["ranked"] == []
    assert not empty.tied_after(10)


def test_tie_after_the_tenth_is_told() -> None:
    def scores(*values: float) -> Ranking:
        return Ranking.of("easylaw-1", "keyword", zip(OTHERS, values, strict=False))

    different = [float(20 - at) for at in range(20)]
    assert not scores(*different).tied_after(10)
    assert scores(*different[:10], different[9], *different[11:]).tied_after(10)  # 10번째와 11번째가 같다
    assert not scores(*different[:9], different[8], *different[10:]).tied_after(10)  # 9번째와 10번째가 같다
    assert not scores(*different[:11], different[10], *different[12:]).tied_after(10)  # 11번째와 12번째가 같다
    assert not scores(*([1.0] * 10)).tied_after(10)  # 11번째가 없다


# ---- 받지 않는 순위


@pytest.mark.parametrize("score", [float("nan"), float("inf"), float("-inf"), True, "1.0", None])
def test_score_must_be_a_number_that_can_be_ordered(score: Any) -> None:
    with pytest.raises(ValueError, match="유한한 수"):
        Found(article("1:1"), score)


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"question_id": ""}, "문항 번호가 없습니다"),
        ({"question_id": 1}, "문항 번호가 없습니다"),
        ({"method": "키워드"}, "방법의 이름"),
        ({"method": ""}, "방법의 이름"),
        ({"ranked": [LINE["ranked"][1], LINE["ranked"][0]]}, "1 제3조의2 다음에 000001 제7조"),  # 낮은 점수가 위
        ({"ranked": [LINE["ranked"][2], LINE["ranked"][1]]}, "2 제1조 다음에 000001 제3조의2"),  # 같은 점수의 차례
        ({"ranked": [LINE["ranked"][0], {**LINE["ranked"][0], "score": 1}]}, "같은 조문이 두 번"),
        ({"ranked": [{"law_id": "000001", "jo": f"{n:04d}00", "score": 1} for n in range(1, 22)]}, "20개까지만"),
        ({"ranked": [{"law_id": "000001", "jo": "7", "score": 1}]}, "여섯 글자"),
    ],
)
def test_ranking_that_breaks_the_rules_is_refused(changes: dict[str, Any], message: str) -> None:
    """고쳐 읽지 않는다. 다시 줄을 세우면 검색하는 쪽의 잘못이 숫자에 가려진다."""
    Ranking.from_json(line())  # 고치지 않은 줄은 받는다
    with pytest.raises(ValueError, match=message):
        Ranking.from_json(line(**changes))


# ---- 쓰고 다시 읽기


def test_file_is_written_and_read_back_unchanged(tmp_path: Path) -> None:
    """점수는 셈한 값 그대로다. 반올림하면 다른 점수가 같아져 차례가 규칙과 어긋날 수 있다."""
    close = [(article("2:1"), 0.1 + 0.2), (article("1:1"), 0.3)]  # 소수 열여섯째 자리에서만 다르다
    rankings = [
        Ranking.from_json(line()),
        Ranking.of("easylaw-2", "embedding", close),
        Ranking.of("easylaw-3", "x", []),
    ]
    path = tmp_path / "dev_rankings.jsonl"
    dump_rankings(path, rankings)
    written = path.read_bytes()
    assert b"\r" not in written and written.count(b"\n") == 3
    assert written.decode().split("\n")[0] == line()
    assert load_rankings(path) == rankings
    assert labels(load_rankings(path)[1]) == ["2:제1조", "1:제1조"]


def test_problem_in_the_file_is_told_by_line(tmp_path: Path) -> None:
    path = tmp_path / "dev_rankings.jsonl"
    with pytest.raises(EvaluateError, match="순위 파일이 없습니다"):
        load_rankings(path)
    for broken in ("{", "", "[]", '{"question_id": "easylaw-1"}', line(ranked=None), line(ranked=[{}])):
        path.write_text(line() + "\n" + broken + "\n", encoding="utf-8")
        with pytest.raises(EvaluateError, match="2번째 줄을 읽지 못했습니다"):
            load_rankings(path)


# ---- 질문 파일과 맞추기

QUESTIONS = [question(number, "1:7") for number in (3, 1, 2)]


def test_rankings_are_arranged_in_the_order_of_the_questions() -> None:
    rankings = [ranking(asked, method) for asked in reversed(QUESTIONS) for method in ("keyword", "embedding")]
    arranged = arrange(rankings, QUESTIONS)
    assert list(arranged) == ["keyword", "embedding"]
    for method, ours in arranged.items():
        assert [(item.question_id, item.method) for item in ours] == [(asked.id, method) for asked in QUESTIONS]


def test_missing_question_stops_the_grading() -> None:
    """빠진 문항을 0으로 세면 점수가 낮아지고 빼고 세면 높아진다. 어느 쪽으로도 세지 않는다."""
    rankings = [ranking(asked, method) for asked in QUESTIONS for method in ("keyword", "embedding")]
    for left_out in range(len(rankings)):
        some = rankings[:left_out] + rankings[left_out + 1 :]
        gone = rankings[left_out]
        with pytest.raises(
            EvaluateError, match=f"^{gone.method}의 순위에 빠진 문항이 1개 있습니다: {gone.question_id}"
        ):
            arrange(some, QUESTIONS)
    many = [question(number, "1:7") for number in range(8)]
    with pytest.raises(EvaluateError, match=r"빠진 문항이 7개 있습니다: easylaw-1, .*easylaw-5 밖에 2개\."):
        arrange([ranking(many[0], "keyword")], many)


def test_question_found_to_be_empty_is_not_missing() -> None:
    rankings = [Ranking.of(asked.id, "keyword", []) for asked in QUESTIONS]
    assert [item.ranked for item in arrange(rankings, QUESTIONS)["keyword"]] == [(), (), ()]


def test_unknown_or_repeated_question_is_refused() -> None:
    rankings = [ranking(asked, "keyword") for asked in QUESTIONS]
    with pytest.raises(EvaluateError, match="질문 파일에 없는 문항이 있습니다: easylaw-9"):
        arrange([*rankings, ranking(question(9, "1:7"), "keyword")], QUESTIONS)
    with pytest.raises(EvaluateError, match="같은 문항이 두 번 있습니다: easylaw-1"):
        arrange([*rankings, ranking(QUESTIONS[1], "keyword")], QUESTIONS)
    with pytest.raises(EvaluateError, match="순위가 하나도 없습니다"):
        arrange([], QUESTIONS)
