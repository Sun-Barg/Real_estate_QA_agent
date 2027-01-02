"""두 실행을 문항끼리 견주는 셈의 시험: 부호 검정, 부트스트랩 구간, 판정을 적는 조건, 견준 글의 숫자.

기록은 요약 시험의 도우미(record_of)로 지어낸다. 기대하는 값은 손으로 셈했거나 다른 방법으로 다시 셈한 것이다.
"""

from __future__ import annotations

import itertools
import math
import random
from collections.abc import Mapping, Sequence
from dataclasses import replace
from fractions import Fraction
from pathlib import Path
from typing import Any

import pytest
from fake_set import make_question
from test_evaluate_summary import CONDITIONS, NOW, cells, graded_of, record_of

from real_estate_qa_agent.answer import Status
from real_estate_qa_agent.evaluate import SETS, paired
from real_estate_qa_agent.evaluate.paired import (
    Pair,
    bootstrap_interval,
    build_comparison,
    cannot_pair,
    not_judged,
    pair_up,
    rate_gain,
    rules_written,
    sign_test,
    verdict,
)
from real_estate_qa_agent.evaluate.summary import Graded
from real_estate_qa_agent.prompt import available_versions
from real_estate_qa_agent.questions import questions_dir, questions_path
from real_estate_qa_agent.questions.draft import LIVE_ONLY, NO_SUCH_APT, OVER_FIFTY, RULE_MEANINGS, TIES, ZERO_TOTAL
from real_estate_qa_agent.questions.spec import Question, load_questions

# ---- 부호 검정


@pytest.mark.parametrize(
    ("more", "fewer", "exact", "written"),
    [
        (8, 1, Fraction(5, 128), "0.039"),
        (7, 1, Fraction(9, 128), "0.070"),
        (6, 0, Fraction(1, 32), "0.031"),
    ],
)
def test_sign_test_gives_the_numbers_in_the_decision(more: int, fewer: int, exact: Fraction, written: str) -> None:
    """v0.3 결정 5에 미리 적어 둔 세 값."""
    assert sign_test(more, fewer) == exact and f"{float(exact):.3f}" == written
    assert sign_test(fewer, more) == exact  # 양쪽 검정이라 어느 쪽이 많은지는 p를 바꾸지 않는다


@pytest.mark.parametrize("trials", range(11))
def test_sign_test_is_the_share_of_outcomes_at_least_as_lopsided(trials: int) -> None:
    """문항마다 늘거나 줄 가능성이 반반일 때의 모든 경우를 늘어놓고, 본 것만큼 또는 그보다 치우친 경우를 센다."""
    outcomes = list(itertools.product((True, False), repeat=trials))
    for more in range(trials + 1):
        smaller = min(more, trials - more)
        lopsided = sum(min(sum(outcome), trials - sum(outcome)) <= smaller for outcome in outcomes)
        assert sign_test(more, trials - more) == Fraction(lopsided, len(outcomes))


@pytest.mark.parametrize(
    ("more", "fewer", "said"),
    [
        (6, 0, "고친 판이 더 많이 맞혔다"),
        (8, 1, "고친 판이 더 많이 맞혔다"),
        (5, 0, "차이를 가리지 못했다"),  # p = 0.0625
        (7, 1, "차이를 가리지 못했다"),
        (0, 0, "차이를 가리지 못했다"),
        (4, 4, "차이를 가리지 못했다"),
        (1, 8, "고친 판이 더 적게 맞혔다"),
    ],
)
def test_verdict_needs_p_below_five_percent(more: int, fewer: int, said: str) -> None:
    assert verdict(more, fewer) == said


def test_verdict_is_strict_at_the_threshold(monkeypatch: pytest.MonkeyPatch) -> None:
    """p가 문턱과 꼭 같으면 가리지 못한 것이다(p < 0.05)."""
    monkeypatch.setattr(paired, "ALPHA", sign_test(6, 0))
    assert verdict(6, 0) == "차이를 가리지 못했다" and verdict(7, 0) == "고친 판이 더 많이 맞혔다"


# ---- 문항끼리 짝짓기

ANSWERED = [make_question(i) for i in ("G01", "G02", "G03", "K01")]
REFUSED = make_question("K02", (), (), sql=None, status=Status.OUT_OF_SCOPE)
QUESTIONS = [*ANSWERED, REFUSED]


def run_of(questions: Sequence[Question], wins: Mapping[str, Sequence[bool | int | None]]) -> list[Graded]:
    """채점한 실행 하나. wins[문항 번호]는 회차마다 맞았는지이고, None은 다시 돌려도 서버의 오류로 끝난 회차,
    400은 다시 돌려도 요청 오류로 끝난 회차다."""
    repeats = len(next(iter(wins.values())))
    records: list[dict[str, Any]] = []
    for repeat in range(1, repeats + 1):
        for question in questions:
            won = wins[question.id][repeat - 1]
            if won is None or won == 400:
                status = 500 if won is None else 400
                records.append(record_of(question, repeat, error_status=status))
                records.append(record_of(question, repeat, attempt=2, error_status=status))
            elif question.status is Status.ANSWERED:
                records.append(record_of(question, repeat, rows=None if won else [[8]]))
            else:
                records.append(record_of(question, repeat, status="out_of_scope" if won else "no_match"))
    return graded_of(questions, repeats, records)


T, F = True, False
BASE = run_of(QUESTIONS, {"G01": (T, T, T), "G02": (F, F, F), "G03": (T, F, T), "K01": (F, F, T), "K02": (T, T, T)})
NEW = run_of(QUESTIONS, {"G01": (T, T, T), "G02": (T, T, F), "G03": (T, T, T), "K01": (F, F, F), "K02": (T, None, T)})


def test_pairs_count_how_often_each_question_was_right() -> None:
    pairs, left_out = pair_up(BASE, NEW, 3)
    assert [(pair.question_id, pair.base, pair.new, pair.gain) for pair in pairs] == [
        ("G01", 3, 3, 0),
        ("G02", 0, 2, 2),
        ("G03", 2, 3, 1),
        ("K01", 1, 0, -1),
    ]
    assert {pair.category for pair in pairs} == {"여러 단계 계산", "답하지 않는 질문의 경계"}
    assert left_out == ["K02"]  # 새 실행의 한 회차가 오류로 빠졌다
    assert pair_up(NEW, BASE, 3)[1] == ["K02"]  # 어느 쪽 실행에서 빠졌든 뺀다


def test_request_error_is_a_wrong_answer_not_a_lost_run() -> None:
    """요청 오류는 분모에 드는 틀린 답이다(v0.3 채점 규칙 4). 그 문항은 견줌에서 빠지지 않는다."""
    base = run_of(ANSWERED[:1], {"G01": (T, T, T)})
    new = run_of(ANSWERED[:1], {"G01": (T, 400, T)})
    assert pair_up(base, new, 3) == ([Pair("G01", "여러 단계 계산", 3, 2)], [])


def test_rate_gain_is_the_difference_of_the_two_rates() -> None:
    pairs, _ = pair_up(BASE, NEW, 3)
    assert rate_gain(pairs, 3) == Fraction(8, 12) - Fraction(6, 12)


# ---- 부트스트랩 구간


def pairs_of(gains: Sequence[int]) -> list[Pair]:
    return [Pair(f"G{n:02d}", "여러 단계 계산", 0, gain) for n, gain in enumerate(gains, start=1)]


def test_interval_of_two_questions_covers_every_resample() -> None:
    """두 문항이면 다시 뽑은 합은 0, 1, 2뿐이고 넷에 하나꼴로 0과 2가 나온다. 양 끝 2.5%를 버려도 0과 2가 남는다."""
    assert bootstrap_interval(pairs_of([1, 0]), 1) == (Fraction(0), Fraction(1))


def test_interval_has_no_width_when_every_question_moved_alike() -> None:
    assert bootstrap_interval(pairs_of([2] * 9), 3) == (Fraction(2, 3), Fraction(2, 3))
    assert bootstrap_interval(pairs_of([0] * 9), 3) == (Fraction(0), Fraction(0))


def test_interval_is_as_wide_as_the_spread_of_the_questions_says() -> None:
    """100문항에서 30문항이 늘고 10문항이 줄면 평균은 0.2, 문항마다의 표준편차는 0.6이다. 평균의 표준오차는 0.06이고
    구간은 0.2 ± 1.96 × 0.06쯤이어야 한다(정규 근사로 따로 셈한 값). 합이 정수라 구간의 끝은 0.01 단위로 나온다."""
    gains = [1] * 30 + [-1] * 10 + [0] * 60
    spread = math.sqrt(sum(gain * gain for gain in gains) / 100 - 0.2**2)
    assert spread == pytest.approx(0.6)
    low, high = bootstrap_interval(pairs_of(gains), 1)
    assert float(low) == pytest.approx(0.2 - 1.96 * spread / 10, abs=0.015)
    assert float(high) == pytest.approx(0.2 + 1.96 * spread / 10, abs=0.015)
    # 회차 수는 눈금만 바꾼다: 세 번씩 물어 문항마다 같은 수만큼 달라졌으면 정답률의 차이는 3분의 1이다.
    assert bootstrap_interval(pairs_of(gains), 3) == (low / 3, high / 3)


def test_interval_is_the_same_every_time_and_follows_the_seed() -> None:
    pairs = pairs_of([2, 1, 0, 0, -1, 3, 0, 1, -2, 0, 1, 1])
    again = bootstrap_interval(pairs, 3)
    assert bootstrap_interval(pairs, 3) == again
    assert again == bootstrap_interval(list(reversed(pairs))[::-1], 3, seed=paired.SEED, resamples=paired.RESAMPLES)
    others = {bootstrap_interval(pairs, 3, seed=seed, resamples=200) for seed in range(20)}
    assert len(others) > 1  # 씨앗이 다르면 구간의 끝이 조금씩 달라진다


def test_interval_cuts_the_same_share_from_both_ends() -> None:
    """되풀이한 횟수가 1,000이면 양 끝에서 25개씩 버리고, 남은 950개의 가장 작은 값과 가장 큰 값이 구간의 끝이다.

    같은 씨앗으로 따로 뽑아 줄 세운 값과 견준다. 문항마다 달라진 수를 3의 거듭제곱으로 두어 다시 뽑은 합이 거의 겹치지
    않게 했다. 합이 겹치면 자리를 한 칸 잘못 세어도 같은 값이 나와 이 시험이 잡지 못한다.
    """
    gains = [3**n for n in range(8)]
    draw = random.Random(7).random
    totals = sorted(sum(gains[int(draw() * 8)] for _ in range(8)) for _ in range(1000))
    kept = totals[25:-25]
    assert len(kept) == 950 and totals[24] < kept[0] and kept[-1] < totals[975]  # 자리를 잘못 세면 값이 달라진다
    low, high = bootstrap_interval(pairs_of(gains), 1, resamples=1000, seed=7)
    assert (low * 8, high * 8) == (kept[0], kept[-1])


def test_decided_numbers_of_the_comparison() -> None:
    """판정의 문턱은 v0.3 결정 5의 값이다. 되풀이하는 횟수, 씨앗, 양 끝에서 버리는 몫은 결과를 보기 전에 굳혀 둔다."""
    assert (paired.ALPHA, paired.TAIL) == (Fraction(1, 20), Fraction(1, 40))
    assert (paired.RESAMPLES, paired.SEED) == (10_000, 20261226)


# ---- 견줄 수 있는지, 판정을 적는지


def same_of(**changes: Any) -> dict[str, Any]:
    ids = [question.id for question in QUESTIONS]
    return CONDITIONS["same"] | {"set": "test", "repeats": 3, "question_ids": ids, "prompt_version": 3} | changes


@pytest.mark.parametrize(
    ("changes", "refusal"),
    [
        ({"set": "dev"}, "두 실행의 세트이(가) 달라 문항끼리 견줄 수 없습니다."),
        ({"questions_sha256": "0" * 64}, "두 실행의 문항 파일이(가) 달라 문항끼리 견줄 수 없습니다."),
        ({"question_ids": ["G01"]}, "두 실행의 문항의 목록이(가) 달라 문항끼리 견줄 수 없습니다."),
        ({"repeats": 1}, "두 실행의 회차 수이(가) 달라 문항끼리 견줄 수 없습니다."),
        (
            {"prompt_version": 2},
            "먼저 적은 실행의 프롬프트 판이 더 뒤의 판입니다. 고치기 전의 판으로 돌린 실행을 먼저 적습니다.",
        ),
        ({"prompt_version": 4, "prompt_sha256": "1" * 64}, None),
        ({"model": "claude-sonnet-5-6"}, None),  # 견줄 수는 있다. 판정만 하지 않는다
        ({}, None),
    ],
)
def test_runs_must_ask_the_same_questions_as_often(changes: dict[str, Any], refusal: str | None) -> None:
    assert cannot_pair(same_of(), same_of(**changes)) == refusal


NEWER = {"prompt_version": 4, "prompt_sha256": "1" * 64}


def test_planned_comparison_is_judged() -> None:
    """v0.3 결정 5: 대표 모델로 새 문항의 시험 세트를 세 번씩 물은 두 실행이고 프롬프트만 다르다."""
    assert not_judged(same_of(), same_of(**NEWER)) == []


@pytest.mark.parametrize(
    ("both", "new_only", "reason"),
    [
        ({"set": "dev"}, {}, "판의 차이를 판정하기로 한 세트(v0.3의 시험 문항)를 물은 실행이 아닙니다"),
        (
            {"set": "v0.2-test", "repeats": 1},
            {},
            "판의 차이를 판정하기로 한 세트(v0.3의 시험 문항)를 물은 실행이 아닙니다",
        ),
        ({"repeats": 1}, {}, "문항마다 3회씩 물은 실행이 아닙니다"),
        ({"model": "claude-sonnet-5-6"}, {}, "대표 모델(claude-opus-5-6)의 두 실행이 아닙니다"),
        ({}, {"model": "claude-sonnet-5-6"}, "대표 모델(claude-opus-5-6)의 두 실행이 아닙니다"),
        ({}, {"prompt_version": 3, "prompt_sha256": "e" * 64}, "두 실행의 프롬프트가 같습니다"),
        ({}, {"commit": "d" * 40}, "프롬프트 밖의 조건이 다릅니다"),
        (
            {},
            {"sql_limits": {"statement_timeout_ms": 5000, "max_rows": 50, "max_calls": 9}},
            "프롬프트 밖의 조건이 다릅니다",
        ),
    ],
)
def test_other_comparisons_get_numbers_only(both: dict[str, Any], new_only: dict[str, Any], reason: str) -> None:
    assert reason in not_judged(same_of(**both), same_of(**NEWER | both | new_only))


# ---- 견준 글


def comparison(base_same: dict[str, Any], new_same: dict[str, Any], **options: Any) -> str:
    return build_comparison(
        ("판3", "판4"), (base_same, new_same), (BASE, NEW), graded_at=("b" * 40, False), now=NOW, **options
    )


def test_numbers_in_the_comparison_are_the_ones_counted_by_hand() -> None:
    """네 문항을 세 번씩: 기준 실행 3, 0, 2, 1번(12번 가운데 6번), 새 실행 3, 2, 3, 0번(8번). K02는 빠진다."""
    text = comparison(same_of(), same_of(**NEWER))
    for line in (
        "# 두 실행 견주기: 판3(기준 실행)과 판4(새 실행)",
        "- 만든 때: 2026-12-22 21:00 (한국 시간)",
        "- 만든 명령: `python -m real_estate_qa_agent.evaluate compare 판3 판4`",
        "- 세트: test(질문 세트 v0.3), 5문항 × 3회 (문항 파일의 해시 ffffffffffff)",
        "- 데이터: 서울 25개 구, 계약월 2020-01 ~ 2026-10, 2026-12-19에 받음",
        "- 프롬프트 밖에서 다른 조건: 없음",
        f"- 채점한 커밋: {'b' * 40}",
        "견주지 않은 문항: K02",
    ):
        assert line in text.splitlines()
    assert cells(text, "새 실행에서 더 많이 맞은 문항") == ["2"]
    assert cells(text, "새 실행에서 더 적게 맞은 문항") == ["1"]
    assert cells(text, "맞은 횟수가 같은 문항") == ["1"]
    assert cells(text, "오류로 빠진 회차가 있어 견주지 않은 문항") == ["1"]
    # 셋 가운데 하나 이하가 한쪽으로 갈 확률의 두 배는 1이다.
    assert "부호 검정의 p는 1.0000입니다" in text
    assert "**차이를 가리지 못했다.** 부호 검정의 p는 1.0000이고 0.05보다 작지 않습니다." in text.splitlines()
    assert cells(text, "기준 실행") == ["6", "12", "50.0%"] and cells(text, "새 실행") == ["8", "12", "66.7%"]
    assert "견준 4문항에서 센 값입니다. 차이(새 실행 - 기준 실행)는 +16.7%포인트이고 95% 구간은 " in text
    assert "(문항을 복원 추출해 10,000번 다시 셈한 부트스트랩의 백분위 구간, 씨앗 20261226)" in text
    assert cells(text, "G. 여러 단계 계산") == ["3", "55.6%", "88.9%", "+33.3", "2", "0"]
    assert cells(text, "K. 답하지 않는 질문의 경계") == ["1", "33.3%", "0.0%", "-33.3", "0", "1"]
    assert cells(text, "**전체**") == ["4", "50.0%", "66.7%", "+16.7", "2", "1"]
    moved = text.split("## 맞은 횟수가 달라진 문항")[1]
    assert [cells(moved, name) for name in ("G02", "G03", "K01")] == [["0", "2"], ["2", "3"], ["1", "0"]]
    assert "G01" not in moved


def test_comparison_tells_how_and_when_each_run_was_made() -> None:
    """두 실행을 같은 커밋에서 잇달아 돌렸는지(v0.3 결정 5) 글에서 볼 수 있다."""

    def on(day: str, graded: Sequence[Graded]) -> list[Graded]:
        """그날 21시부터 1분마다 한 번씩 돌린 실행. 기록의 차례가 때의 차례와 달라도 된다."""
        times = [f"{day}T21:{minute:02d}:00+09:00" for minute in range(len(graded))]
        return [
            replace(item, record={**item.record, "started_at": time})
            for item, time in zip(graded, reversed(times), strict=True)
        ]

    runs = (on("2027-01-04", BASE), on("2027-01-05", NEW))
    sames = (same_of(), same_of(**NEWER))
    text = build_comparison(("판3", "판4"), sames, runs, graded_at=("b" * 40, False), now=NOW)
    for label, prompt, sha, day in (
        ("기준 실행 판3", 3, "e" * 12, "2027-01-04"),
        ("새 실행 판4", 4, "1" * 12, "2027-01-05"),
    ):
        line = (
            f"- {label}: 모델 claude-opus-5-6, 시스템 프롬프트 판 {prompt} (해시 {sha}), 실행한 커밋 {'c' * 40}, "
            f"문항을 시작한 때 처음 {day} 21:00, 마지막 {day} 21:14"
        )
        assert line in text.splitlines()


def test_interval_in_the_comparison_is_the_one_the_function_gives() -> None:
    low, high = bootstrap_interval(pair_up(BASE, NEW, 3)[0], 3, resamples=500, seed=3)
    text = comparison(same_of(), same_of(**NEWER), resamples=500, seed=3)
    assert low < Fraction(1, 6) < high
    assert f"95% 구간은 {100 * float(low):+.1f} ~ {100 * float(high):+.1f}%포인트입니다" in text
    assert "(문항을 복원 추출해 500번 다시 셈한 부트스트랩의 백분위 구간, 씨앗 3)" in text


def test_comparison_that_was_not_planned_carries_no_verdict() -> None:
    text = comparison(same_of(set="dev"), same_of(set="dev", commit="d" * 40, **NEWER))
    judged = text.split("## 판정")[1].split("## ")[0].strip().splitlines()
    assert judged == [
        "판정하지 않습니다. 평가 계획이 판정하기로 한 견줌이 아니어서 숫자만 적습니다.",
        "",
        "- 판의 차이를 판정하기로 한 세트(v0.3의 시험 문항)를 물은 실행이 아닙니다.",
        "- 프롬프트 밖의 조건이 다릅니다.",
    ]
    assert "고친 판" not in text and "가리지 못했다" not in text
    assert f"- 프롬프트 밖에서 다른 조건: commit(기준 실행 None, 새 실행 '{'d' * 40}')" in text.splitlines()
    assert cells(text, "새 실행에서 더 많이 맞은 문항") == ["2"]  # 숫자는 그대로 적는다


def test_verdict_names_the_better_prompt_when_the_sign_test_tells() -> None:
    questions = [make_question(f"G{n:02d}") for n in range(1, 8)]
    base = run_of(questions, {question.id: (F, F, F) for question in questions})
    new = run_of(questions, {question.id: (T, F, F) for question in questions[:6]} | {"G07": (F, F, F)})
    sames = (same_of(question_ids=[q.id for q in questions]), same_of(question_ids=[q.id for q in questions], **NEWER))
    text = build_comparison(("판3", "판4"), sames, (base, new), graded_at=("b" * 40, False), now=NOW)
    assert "**고친 판이 더 많이 맞혔다.** 부호 검정의 p는 0.0312이고 0.05보다 작습니다." in text.splitlines()
    text = build_comparison(("판3", "판4"), sames, (new, base), graded_at=("b" * 40, False), now=NOW)
    assert "**고친 판이 더 적게 맞혔다.** 부호 검정의 p는 0.0312이고 0.05보다 작습니다." in text.splitlines()
    assert "맞은 횟수가 달라진 문항이 없습니다." in build_comparison(
        ("판3", "판4"), sames, (base, base), graded_at=("b" * 40, False), now=NOW
    )


# ---- 프롬프트에 적어 준 규칙을 묻는 문항과 나머지

ASKED, REST = "적어 준 규칙을 묻는 문항", "나머지 문항"
HEADING = "## 프롬프트에 적어 준 규칙을 묻는 문항과 나머지"


def test_rules_written_between_two_versions_of_the_prompt() -> None:
    """판 4에 적은 정답 규칙은 셋이다. 두 판 사이에 적은 것만 센다."""
    three = (NO_SUCH_APT, TIES, OVER_FIFTY)
    assert rules_written(3, 4) == rules_written(1, 4) == three
    assert rules_written(3, 3) == rules_written(4, 4) == rules_written(1, 3) == rules_written(4, 5) == ()
    # 판 4부터는 판마다 줄이 있어야 한다. 새로 적은 규칙이 없으면 빈 묶음을 적는다. 빠뜨리면 그 판의 규칙을 묻는 문항이
    # 조용히 '나머지'로 간다.
    assert set(paired.WRITTEN_RULES) == {version for version in available_versions() if version >= 4}


def test_rules_of_two_later_versions_add_up(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(paired, "WRITTEN_RULES", {5: ("다섯째",), 4: ("넷째", "또 넷째")})
    assert rules_written(3, 5) == ("넷째", "또 넷째", "다섯째")
    assert rules_written(4, 5) == ("다섯째",) and rules_written(3, 4) == ("넷째", "또 넷째")


def test_written_rules_have_the_names_used_in_the_question_files() -> None:
    """이름이 문항 파일의 것과 다르면 그 규칙을 묻는 문항이 조용히 '나머지'로 간다."""
    version, split = SETS["dev"]
    folder = Path(__file__).parents[1] / questions_dir(version)
    in_the_file = {rule for question in load_questions(questions_path(folder, split)) for rule in question.rules}
    for rule in rules_written(3, 4):
        assert rule in RULE_MEANINGS and rule in in_the_file


def split_runs(new_wins: Mapping[str, Sequence[bool | int | None]]) -> tuple[list[Graded], list[Graded], list[str]]:
    """적어 준 규칙을 묻는 문항 둘(H01, H02)과 나머지 셋. H03은 적어 주지 않은 규칙을 묻는다. 기준 실행은 H를 모두 틀렸다."""
    questions = [
        make_question("G01", rules=(LIVE_ONLY,)),
        make_question("H01", rules=(LIVE_ONLY, TIES)),
        make_question("H02", (), (), sql=None, status=Status.NO_MATCH, rules=(NO_SUCH_APT,)),
        make_question("H03", rules=(LIVE_ONLY, ZERO_TOTAL)),
        make_question("K01"),
    ]
    base_wins = {"G01": (T, T, F), "H01": (F, F, F), "H02": (F, F, F), "H03": (F, F, F), "K01": (T, T, T)}

    def run(wins: Mapping[str, Sequence[bool | int | None]]) -> list[Graded]:
        """H02는 '해당 거래 없음'이 정답이고 틀린 답은 0건이라고 답한 것이다."""
        graded = run_of([q for q in questions if q.id != "H02"], {i: w for i, w in wins.items() if i != "H02"})
        records = []
        for repeat, won in enumerate(wins["H02"], start=1):
            if won is None:
                records += [record_of(questions[2], repeat, attempt=n, error_status=500) for n in (1, 2)]
            else:
                records.append(record_of(questions[2], repeat, rows=[[0]], status="no_match" if won else "answered"))
        return [*graded, *graded_of([questions[2]], 3, records)]

    return run(base_wins), run({**base_wins, **new_wins}), [question.id for question in questions]


def split_text(new_wins: Mapping[str, Sequence[bool | int | None]], *, prompts: tuple[int, int] = (3, 4)) -> str:
    base, new, ids = split_runs(new_wins)
    shas = {version: str(version) * 64 for version in prompts}
    sames = tuple(same_of(question_ids=ids, prompt_version=version, prompt_sha256=shas[version]) for version in prompts)
    return build_comparison(("앞", "뒤"), sames, (base, new), graded_at=("b" * 40, False), now=NOW)


def test_questions_that_ask_the_written_rules_are_counted_apart() -> None:
    """H01은 0번에서 3번으로, H02는 0번에서 2번으로 늘고, 나머지에서는 G01이 2번에서 1번으로 줄었다."""
    text = split_text({"H01": (T, T, T), "H02": (T, F, T), "G01": (T, F, F)})
    assert cells(text, ASKED) == ["2", "0.0%", "83.3%", "+83.3", "2", "0"]
    assert cells(text, REST) == ["3", "55.6%", "44.4%", "-11.1", "0", "1"]
    # 두 묶음을 더하면 견준 문항 모두다. 판정은 합친 것에서 하나다.
    assert cells(text, "**전체**") == ["5", "33.3%", "60.0%", "+26.7", "2", "1"]
    assert "**차이를 가리지 못했다.** 부호 검정의 p는 1.0000이고 0.05보다 작지 않습니다." in text.splitlines()


def test_one_question_lost_among_the_others_undoes_the_verdict() -> None:
    """평가 계획의 '판정을 읽는 법': 규칙을 적어 준 여섯 문항이 모두 늘어도, 규칙이 없는 한 문항이 줄면 가리지 못한다."""
    questions = [*(make_question(f"H{n:02d}", rules=(TIES,)) for n in range(1, 7)), make_question("G01")]
    ids = [question.id for question in questions]
    base = run_of(questions, {question_id: (F, F, F) for question_id in ids} | {"G01": (T, T, T)})
    won = {question_id: (T, T, T) for question_id in ids}
    for wins, said in (
        (won, "**고친 판이 더 많이 맞혔다.** 부호 검정의 p는 0.0312이고 0.05보다 작습니다."),
        (won | {"G01": (T, T, F)}, "**차이를 가리지 못했다.** 부호 검정의 p는 0.1250이고 0.05보다 작지 않습니다."),
    ):
        sames = (same_of(question_ids=ids), same_of(question_ids=ids, **NEWER))
        new = run_of(questions, wins)
        text = build_comparison(("앞", "뒤"), sames, (base, new), graded_at=("b" * 40, False), now=NOW)
        assert said in text.splitlines()
        assert cells(text, ASKED)[-2:] == ["6", "0"]


def test_the_two_groups_come_right_after_the_verdict_and_carry_none() -> None:
    text = split_text({"H01": (T, T, T), "H02": (T, T, T)})
    headings = [line for line in text.splitlines() if line.startswith("## ")]
    assert headings[:3] == ["## 판정", HEADING, "## 문항마다 맞은 횟수"]
    section = text.split(HEADING)[1].split("\n## ")[0]
    for said in ("고친 판", "가리지 못했다", "p는"):
        assert said not in section
    assert (
        "적어 준 규칙은 새 실행의 프롬프트(판 4)에 있고 기준 실행의 프롬프트(판 3)에 없는 정답 규칙입니다"
        "(없는 단지, 순위의 동률, 50행을 넘는 표). 두 묶음은 판정하지 않고 숫자만 적습니다."
    ) in section.splitlines()


def test_the_two_groups_are_shown_when_the_comparison_is_not_judged_too() -> None:
    """둘째 모델의 두 실행에도 적는다. 판정의 글만 없다."""
    base, new, ids = split_runs({"H01": (T, T, T)})
    both = {"model": "claude-sonnet-5-6", "question_ids": ids}
    sames = (same_of(**both), same_of(**both, **NEWER))
    text = build_comparison(("앞", "뒤"), sames, (base, new), graded_at=("b" * 40, False), now=NOW)
    assert "판정하지 않습니다." in text and "고친 판" not in text
    assert cells(text, ASKED)[-2:] == ["1", "0"] and cells(text, REST)[-2:] == ["0", "0"]


def test_group_without_a_question_left_is_shown_as_empty() -> None:
    """적어 준 규칙을 묻는 문항이 모두 오류로 빠져도 절은 남는다. 없던 일처럼 사라지면 빠진 것을 알 수 없다."""
    text = split_text({"H01": (T, None, T), "H02": (None, T, T)})
    assert cells(text, ASKED) == ["0", "-", "-", "-", "0", "0"]
    assert cells(text, REST) == ["3", "55.6%", "55.6%", "0.0", "0", "0"]
    assert "견주지 않은 문항: H01, H02" in text.splitlines()


def test_no_groups_when_nothing_was_written_or_nothing_asks_it() -> None:
    assert HEADING in split_text({})
    assert HEADING not in split_text({}, prompts=(2, 3))  # 두 판 사이에 적은 규칙이 없다
    assert HEADING not in comparison(same_of(), same_of(**NEWER))  # 그 규칙을 묻는 문항이 없는 세트


def test_comparison_with_nothing_to_compare_says_so() -> None:
    lost = run_of(QUESTIONS, {question.id: (None, T, T) for question in QUESTIONS})
    text = build_comparison(
        ("판3", "판4"), (same_of(), same_of(**NEWER)), (BASE, lost), graded_at=("b" * 40, False), now=NOW
    )
    assert "**견줄 문항이 없습니다. 5문항 모두에 오류로 빠진 회차가 있습니다.**" in text.splitlines()
    assert "## " not in text


def test_comparison_leaves_out_the_questions_and_the_answers() -> None:
    text = comparison(same_of(), same_of(**NEWER))
    for secret in ("질문 글", "비밀 거래 행", "비밀 답 글", "SELECT"):
        assert secret not in text
    width = None
    for line in text.splitlines():  # 표의 줄마다 칸 수가 머리와 같다
        if not line.startswith("|"):
            width = None
            continue
        width = width or line.count("|")
        assert line.count("|") == width, line
