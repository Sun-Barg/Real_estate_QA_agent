"""검색 채점의 요약 글과 채점 결과의 줄. 가짜 질문 여덟으로 지어낸 실행이고, 기대하는 수는 손으로 센 것이다."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import UTC
from fractions import Fraction
from pathlib import Path

import pytest
from fake_search import COMMIT, NOW, article, question, ranking, save_questions, save_run, use_folder_as_repository

from real_estate_qa_agent.search_eval import EMBEDDING, HYBRID, KEYWORD, RRF, TEST_METHODS, compare, summary
from real_estate_qa_agent.search_eval.metrics import grade_all
from real_estate_qa_agent.search_eval.rankings import Ranking
from real_estate_qa_agent.search_eval.runs import Overlap, Run, read_run
from real_estate_qa_agent.search_eval.summary import build_summary, grade_line, p_text, points

# 여섯은 정답이 하나, 둘은 정답이 둘이다. 정답 조문은 모두 열이고 첫째 법령의 것이 일곱, 둘째 법령의 것이 셋이다.
QUESTIONS = [
    *(question(number, f"1:{number}") for number in range(1, 7)),
    question(7, "1:7", "2:1", source="molit"),
    question(8, "2:2", "2:3-2", source="molit"),
]
# 방법마다, 질문의 차례로 정답이 놓인 자리
PLACES: dict[str, list[tuple[int | None, ...]]] = {
    KEYWORD: [(1,), (4,), (None,), (11,), (None,), (None,), (2, None), (None, None)],
    EMBEDDING: [(1,), (2,), (1,), (3,), (5,), (6,), (9, 10), (None, 12)],
    HYBRID: [(1,), (1,), (1,), (1,), (10,), (11,), (1, 2), (3, None)],
    RRF: [(None,), (None,), (None,), (None,), (None,), (None,), (None, None), (None, None)],
}
GRADED_AT = ("b" * 40, False)


def rankings_of(places: Mapping[str, Sequence[tuple[int | None, ...]]]) -> list[Ranking]:
    made = []
    for method, ours in places.items():
        for asked, ranks in zip(QUESTIONS, ours, strict=True):
            put = {
                rank: f"{int(answer.law_id)}:{int(answer.jo[:4])}-{int(answer.jo[4:])}"
                for rank, answer in zip(ranks, asked.answers, strict=True)
                if rank
            }
            made.append(ranking(asked, method, put))
    return made


def overlaps() -> list[Overlap]:
    """겹친 비율: 0/4, 1/4, 1/2, 3/4, 0/0, 1/5, 1/4, 4/4, 2/4, 3/7."""
    pairs = [(asked.id, answer) for asked in QUESTIONS for answer in asked.answers]
    counts = [(4, 0), (4, 1), (4, 2), (4, 3), (0, 0), (5, 1), (4, 1), (4, 4), (4, 2), (7, 3)]
    return [Overlap(*pair, *count) for pair, count in zip(pairs, counts, strict=True)]


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = use_folder_as_repository(tmp_path, monkeypatch)
    for split in ("dev", "test"):
        save_questions(folder, split, QUESTIONS)
    return folder


def run_of(name: str, places: Mapping[str, Sequence[tuple[int | None, ...]]] = PLACES) -> Run:
    save_run(name, rankings_of(places), QUESTIONS, overlaps=overlaps(), packages={"python": "3.13.0", "가짜": "1.2"})
    return read_run(name)


def text_of(run: Run) -> str:
    return build_summary(run, grade_all(run.questions, run.rankings), graded_at=GRADED_AT, now=NOW.astimezone(UTC))


def table(text: str, title: str) -> list[list[str]]:
    """제목이 title인 절의 표에서 머리를 뺀 줄들."""
    section = text.split(f"# {title}\n", 1)[1].split("\n#", 1)[0]
    rows = [line.strip("| ").split(" | ") for line in section.splitlines() if line.startswith("| ")]
    return rows[2:] if rows[1][0] == "---" else rows


# ---- 숫자


def test_metrics_of_every_method(repo: Path) -> None:
    rows = table(text_of(run_of("test")), "지표")
    assert [row[0] for row in rows] == ["키워드", "임베딩", "하이브리드", "RRF", "(있을 수 있는 가장 높은 값)"]
    # 키워드: 1번째에 하나, 2번째에 반(정답 둘 가운데 하나), 4번째에 하나, 11번째에 하나
    assert rows[0][1:6] == ["12.5%", "18.8%", "31.2%", "31.2%", "43.8%"]
    # 임베딩: 위 10개에 일곱 문항을 모두 찾고, 여덟째는 12번째에 반만 있다
    assert rows[1][1:6] == ["25.0%", "50.0%", "62.5%", "87.5%", "93.8%"]
    assert rows[2][1:6] == ["56.2%", "68.8%", "68.8%", "81.2%", "93.8%"]
    assert rows[3][1:] == ["0.0%"] * 5 + ["0.000"]
    # 정답이 둘인 문항 둘은 recall@1이 가장 높아도 반이다
    assert rows[4][1:] == ["87.5%", "100.0%", "100.0%", "100.0%", "100.0%", "1.000"]
    # (1 + 1/log2(5) + 0.63093/1.63093) / 8
    assert rows[0][6] == f"{(1 + 0.430677 + 0.630930 / 1.630930) / 8:.3f}"


def test_judged_comparisons(repo: Path) -> None:
    """임베딩은 키워드보다 네 문항(3, 4, 5, 6)에서 1, 7번에서 반 높다. 하이브리드는 임베딩보다 8번에서 반 높고 6번에서 1 낮다."""
    text = text_of(run_of("test"))
    first, second = table(text, "판정")
    assert first[:2] == ["임베딩 - 키워드", "+56.2"] and first[3:] == [
        "5",
        "0",
        "0.0625",  # 다섯이 모두 한쪽이면 2/32
        "0.1250",
        "**차이를 가리지 못했다**",
    ]
    assert second[:2] == ["하이브리드 - 임베딩", "-6.2"]
    assert second[3:] == ["1", "1", "1.0000", "1.0000", "**차이를 가리지 못했다**"]
    low, high = compare.bootstrap_interval([Fraction(0), Fraction(0), *[Fraction(1)] * 4, Fraction(1, 2), Fraction(0)])
    assert first[2] == f"{points(low)} ~ {points(high)}"
    assert (
        "v1.0에 붙일 방법: **임베딩**. 하이브리드가 임베딩보다 유의하게 높지 않아 키워드와 임베딩 가운데 골랐습니다. "
        "recall@10이 높은 쪽입니다(키워드 31.2%, 임베딩 87.5%)." in text
    )
    assert "보정한 p가 0.05보다 작으면" in text and "10,000번" in text and "씨앗 20270102" in text
    assert "둘씩 견준" not in text  # 판정하지 않는 견줌의 문항 수는 시험의 요약에 적지 않는다


def test_significant_difference_is_told(repo: Path) -> None:
    found, missed = [(1,)] * 6 + [(1, 2)] * 2, [(None,)] * 6 + [(None, None)] * 2
    places = {KEYWORD: missed, EMBEDDING: missed, HYBRID: found, RRF: found}
    text = text_of(run_of("test", places))
    assert [row[-1] for row in table(text, "판정")] == ["**차이를 가리지 못했다**", "**하이브리드 쪽이 높다**"]
    assert table(text, "판정")[1][5:7] == ["0.0078", "0.0156"]  # 2 / 2^8과 그 두 배
    why = "하이브리드가 임베딩보다 유의하게 높고 셋 가운데 recall@10이 가장 높습니다."
    assert f"v1.0에 붙일 방법: **하이브리드**. {why}" in text


def test_hybrid_below_the_other_single_method_is_not_chosen(repo: Path) -> None:
    """임베딩보다 유의하게 높지만 키워드보다 낮은 하이브리드. 판정의 글은 그대로 두고, 고르지 않은 까닭을 적는다."""
    found, missed = [(1,)] * 6 + [(1, 2)] * 2, [(None,)] * 6 + [(None, None)] * 2
    places = {KEYWORD: found, EMBEDDING: missed, HYBRID: [(None,), *found[1:]], RRF: found}
    text = text_of(run_of("test", places))
    assert [row[-1] for row in table(text, "판정")] == ["**키워드 쪽이 높다**", "**하이브리드 쪽이 높다**"]
    assert (
        "v1.0에 붙일 방법: **키워드**. 하이브리드가 임베딩보다 유의하게 높지만 키워드보다 높지는 않아"
        "(하이브리드 87.5%, 키워드 100.0%) 키워드와 임베딩 가운데 골랐습니다. "
        "recall@10이 높은 쪽입니다(키워드 100.0%, 임베딩 0.0%)." in text
    )


@pytest.mark.parametrize(
    ("keyword", "chosen"),
    [
        # 정답이 하나인 여섯 문항에서 키워드는 2번째, 임베딩은 1번째에 찾는다. (6 × 0.63093 + 2) / 8 = 0.723
        ((2,), "**임베딩**. 하이브리드가 {}. recall@10이 같아 nDCG@10이 높은 쪽입니다(키워드 0.723, 임베딩 1.000)."),
        ((1,), "**키워드**. 하이브리드가 {}. recall@10과 nDCG@10이 모두 같아 모델을 부르지 않는 키워드입니다."),
    ],
)
def test_reason_follows_the_rule_that_decided(repo: Path, keyword: tuple[int], chosen: str) -> None:
    """recall@10이 같을 때 'recall@10이 높은 쪽'이라고 적지 않는다."""
    two = [(1, 2)] * 2
    found = [(1,)] * 6 + two
    places = {KEYWORD: [keyword] * 6 + two, EMBEDDING: found, HYBRID: [(None,)] * 6 + two, RRF: found}
    why_not_hybrid = "임베딩보다 유의하게 높지 않아 키워드와 임베딩 가운데 골랐습니다"
    assert f"v1.0에 붙일 방법: {chosen.format(why_not_hybrid)}\n" in text_of(run_of("test", places))


def test_numbers_by_source_law_and_overlap(repo: Path) -> None:
    text = text_of(run_of("test"))
    assert "판정하지 않고 숫자만 적습니다." in text
    assert table(text, "질문의 출처마다의 recall@10") == [
        ["법제처 생활법령 백문백답", "6", "33.3%", "100.0%", "83.3%", "0.0%"],
        ["국토교통부 1차 법령해석", "2", "25.0%", "50.0%", "75.0%", "0.0%"],
    ]
    # 정답 조문 하나하나를 센다. 7번의 두 정답은 서로 다른 법령의 것이다
    assert table(text, "법령마다 위 10개에 든 정답 조문의 수") == [
        ["가상주택법", "7", "3", "7", "6", "0"],
        ["가상임대차법", "3", "0", "1", "2", "0"],
    ]
    # 1/4과 1/2은 위쪽 묶음에 든다. 질문에 낱말이 없으면(0/0) 0으로 본다
    assert table(text, "낱말이 겹치는 정도마다 위 10개에 든 정답 조문의 수") == [
        ["1/4 미만", "3", "1", "3", "2", "0"],  # 1번, 5번, 6번
        ["1/4 이상 1/2 미만", "3", "2", "2", "2", "0"],  # 2번, 7번의 첫째, 8번의 둘째
        ["1/2 이상", "4", "0", "3", "4", "0"],  # 3번, 4번, 7번의 둘째, 8번의 첫째
    ]
    assert "가장 낮은 것이 0.00" in text and "자리가 0.20, 0.43, 0.50, 가장 높은 것이 1.00입니다" in text


def test_groups_without_questions_are_left_out(repo: Path) -> None:
    only = [replace(asked, id=f"easylaw-{asked.source_id}", source="easylaw") for asked in QUESTIONS]
    save_questions(repo, "dev", only)
    places = [ranking(asked, KEYWORD) for asked in only]
    save_run("dev", places, only)
    text = text_of(read_run("dev"))
    assert [row[0] for row in table(text, "질문의 출처마다의 recall@10")] == ["법제처 생활법령 백문백답"]
    assert "가상등기법" not in text  # 정답이 없는 법령이다


def test_shape_of_the_rankings(repo: Path) -> None:
    """짧은 순위, 빈 순위, 10번째와 11번째의 동점을 센다."""
    made = {(item.method, item.question_id): item for item in rankings_of(PLACES)}
    first, second, third = (asked.id for asked in QUESTIONS[:3])
    made[KEYWORD, first] = Ranking.of(first, KEYWORD, [])
    made[KEYWORD, second] = ranking(QUESTIONS[1], KEYWORD, size=19)
    scores = [*range(20, 10, -1), 11, *range(9, 0, -1)]  # 10번째와 11번째만 같다
    made[EMBEDDING, third] = Ranking.of(third, EMBEDDING, [(article(f"3:{20 - at}"), s) for at, s in enumerate(scores)])
    save_run("test", list(made.values()), QUESTIONS)
    assert table(text_of(read_run("test")), "순위의 모양") == [
        ["키워드", "1", "2", "0"],
        ["임베딩", "0", "0", "1"],
        ["하이브리드", "0", "0", "0"],
        ["RRF", "0", "0", "0"],
    ]


# ---- 조건


def test_conditions_are_written_with_the_numbers(repo: Path) -> None:
    run = run_of("test")
    text = text_of(run)
    for line in (
        "# 법령 검색의 채점: test",
        "- 만든 때: 2027-01-14 21:03 (한국 시간)",
        "- 만든 명령: `python -m real_estate_qa_agent.search_eval grade test`",
        (
            "- 질문: v0.4의 시험 8문항(법제처 생활법령 백문백답 6, 국토교통부 1차 법령해석 2). "
            f"질문 파일의 해시 {run.conditions['questions_sha256'][:12]}"
        ),
        "- 정답 조문: 10개(문항마다 1 ~ 2개)",
        "- 검색한 법령: 3개, 조문 132개(법령마다의 시행일과 조문 수는 `test_conditions.json`에 있음)",
        f"- 검색을 시작한 때와 커밋: 2027-01-14 21:03, {COMMIT}",
        f"- 채점한 커밋: {'b' * 40}",
        "- 판: python 3.13.0, 가짜 1.2",
        "  - 키워드(`keyword`): k1 1.5, b 0.75",
        "  - 하이브리드(`hybrid`): weight 0.4",
    ):
        assert line in text.split("\n"), line
    assert build_summary(run, grade_all(run.questions, run.rankings), graded_at=("c" * 40, True), now=NOW).count(
        f"- 채점한 커밋: {'c' * 40}(커밋하지 않은 변경 있음)\n"
    )


def test_questions_are_not_told_one_by_one(repo: Path) -> None:
    """요약에는 문항의 글도 번호도 없다. 시험의 결과를 적는 문서로 그대로 옮길 수 있다."""
    for name in ("dev", "test"):
        text = text_of(run_of(name))
        assert "가상의 질문" not in text and "easylaw-" not in text and "molit-" not in text


# ---- 판정을 적지 않는 실행


def test_dev_is_not_judged(repo: Path) -> None:
    text = text_of(run_of("dev", {**PLACES, "hybrid-w03": PLACES[KEYWORD]}))
    section = text.split("## 판정\n", 1)[1].split("\n## ", 1)[0]
    assert "dev는 방법과 설정을 고르는 데 쓴 질문입니다." in section
    assert (
        "시험에서 하이브리드와 견줄 쪽: **임베딩**. recall@10이 높은 쪽입니다(키워드 31.2%, 임베딩 87.5%)." in section
    )
    assert "v1.0" not in text and "보정한 p" not in text and "95% 구간" not in text
    assert [row[0] for row in table(text, "지표")][:5] == ["키워드", "임베딩", "하이브리드", "RRF", "hybrid-w03"]
    # 문항 수를 정할 때 가정한 비율(20%와 5%)과 견줄 것
    assert table(text, "둘씩 견준 recall@10") == [
        ["임베딩 - 키워드", "+56.2", "5 (62.5%)", "0 (0.0%)", "3"],
        ["하이브리드 - 키워드", "+50.0", "5 (62.5%)", "0 (0.0%)", "3"],
        ["하이브리드 - 임베딩", "-6.2", "1 (12.5%)", "1 (12.5%)", "6"],
    ]


def test_dev_with_one_method_has_nothing_to_compare(repo: Path) -> None:
    text = text_of(run_of("dev", {KEYWORD: PLACES[KEYWORD]}))
    assert "견줄 쪽" not in text and "둘씩 견준" not in text
    assert [row[0] for row in table(text, "지표")] == ["키워드", "(있을 수 있는 가장 높은 값)"]


@pytest.mark.parametrize(
    ("baseline", "changes", "reason"),
    [
        (None, {}, "하이브리드와 견줄 쪽을 평가 계획에서 아직 정하지 않았습니다."),
        (EMBEDDING, {"uncommitted": True}, "커밋하지 않은 변경이 있는 코드로 검색한 실행입니다."),
        (EMBEDDING, {"commit": None}, "커밋하지 않은 변경이 있는 코드로 검색한 실행입니다."),
    ],
)
def test_test_run_outside_the_plan_is_not_judged(
    repo: Path, baseline: str | None, changes: dict[str, object], reason: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = run_of("test")
    monkeypatch.setattr(compare, "HYBRID_BASELINE", baseline)
    text = text_of(replace(run, conditions={**run.conditions, **changes}))
    section = text.split("## 판정\n", 1)[1].split("\n## ", 1)[0]
    assert section == f"\n판정하지 않고 숫자만 적습니다.\n\n- {reason}\n"
    assert "가리지 못했다" not in text and "v1.0" not in text and "보정한 p" not in text


def test_baseline_of_the_plan_is_used(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(compare, "HYBRID_BASELINE", KEYWORD)
    text = text_of(run_of("test"))
    assert table(text, "판정")[1][0] == "하이브리드 - 키워드"
    assert "하이브리드가 키워드보다 유의하게 높지 않아" in text


# ---- 채점 결과의 줄과 숫자를 적는 법


def test_line_of_one_question(repo: Path) -> None:
    run = run_of("test")
    graded = grade_all(run.questions, run.rankings)
    assert grade_line(EMBEDDING, graded[EMBEDDING][6]) == {
        "question_id": "molit-7",
        "method": "embedding",
        "answers": [{"law_id": "000001", "jo": "000700", "rank": 9}, {"law_id": "000002", "jo": "000100", "rank": 10}],
        "found": {"1": 0, "3": 0, "5": 0, "10": 2, "20": 2},
        "ndcg10": pytest.approx((0.30103 + 0.28906) / 1.63093, abs=1e-5),
    }
    assert grade_line(EMBEDDING, graded[EMBEDDING][7])["answers"] == [
        {"law_id": "000002", "jo": "000200", "rank": None},
        {"law_id": "000002", "jo": "000302", "rank": 12},
    ]
    assert list(graded) == list(TEST_METHODS)


@pytest.mark.parametrize(
    ("value", "written"),
    [(Fraction(1, 7), "+14.3"), (Fraction(-1, 30), "-3.3"), (Fraction(0), "0.0"), (Fraction(-1, 9999), "0.0")],
)
def test_points_have_a_sign_unless_zero(value: Fraction, written: str) -> None:
    assert points(value) == written


def test_small_p_is_not_written_as_zero() -> None:
    assert p_text(Fraction(1, 2**40)) == "0.0001 미만" and p_text(Fraction(1, 10_000)) == "0.0001"
    assert p_text(Fraction(1, 16)) == "0.0625" and p_text(Fraction(1)) == "1.0000"


def test_edges_of_the_overlap_groups() -> None:
    """평가 계획을 굳힐 때 dev의 분포를 보고 정한다. 그때 이 값도 함께 고친다."""
    assert summary.OVERLAP_EDGES == (Fraction(1, 4), Fraction(1, 2))
