"""두 실행을 문항끼리 짝지어 견준다(v0.3 결정 5): 부호 검정, 정답률의 차이와 그 부트스트랩 구간.

같은 문항을 같은 횟수로 물은 두 실행에서 문항마다 맞은 횟수를 센다. 먼저 적은 쪽이 기준 실행(고치기 전의 프롬프트),
뒤에 적은 쪽이 새 실행(고친 프롬프트)이다. 표본은 문항이다. 같은 문항을 되물은 회차는 표본을 늘리지 않는다(요약의
표준오차에서 n을 문항 수로 두는 것과 같다).

- 부호 검정: 새 실행에서 더 많이 맞은 문항 수와 더 적게 맞은 문항 수로 한다. 맞은 횟수가 같은 문항은 뺀다. 양쪽
  검정이고 p는 이항 분포에서 그대로 셈한다(정규 근사를 쓰지 않는다).
- 크기: 정답률의 차이(새 실행 - 기준 실행)와 그 95% 구간. 구간은 문항을 그 수만큼 복원 추출해 차이를 다시 내는 일을
  되풀이한 부트스트랩의 백분위 구간이다. 씨앗을 굳혀 두어 같은 기록에서는 언제나 같은 구간이 나온다.
- 다시 돌려도 '오류'로 끝난 회차가 있는 문항은 맞은 횟수를 견줄 수 없어 뺀다. 몇 문항인지 적는다.
- 나눠 적기: 새 실행의 프롬프트에 새로 적힌 정답 규칙을 묻는 문항과 나머지 문항의 수를 판정 바로 아래에 나눠 적는다.
  차이가 적어 준 규칙에서 왔는지 다른 문항에서 왔는지 보이려는 것이다. 판정의 셈은 바꾸지 않는다.

판정의 글은 평가 계획이 판정하기로 한 견줌에만 적는다(not_judged). dev의 실행, 둘째 모델의 실행, 나눠 적은 두 묶음과
종류마다의 차이는 숫자만 적는다. 판정을 읽는 법은 docs/evaluation_v0.3.md에 있다.
"""

from __future__ import annotations

import random
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from fractions import Fraction
from math import comb
from typing import Any

from ..questions.draft import NO_SUCH_APT, OVER_FIFTY, TIES
from ..report import KST, markdown_table
from . import REPEATS, asks_test_questions, set_label
from .summary import ALL, PASS_MODEL, PASS_SET, Graded, commit_label, data_line, run_commits, run_times

# 판정의 문턱(양쪽 p가 이보다 작아야 한다), 부트스트랩을 되풀이하는 횟수와 씨앗, 구간의 양 끝에서 버리는 몫.
ALPHA = Fraction(5, 100)
RESAMPLES = 10_000
SEED = 20261226
TAIL = Fraction(25, 1000)

# 시스템 프롬프트의 판마다 새로 적은 정답 규칙(docs/design_v0.3.md의 '시스템 프롬프트(판 4)'). 이름은 문항 파일의 rules에
# 있는 것이다. 그 규칙을 묻는 문항과 나머지를 나눠 적는 데만 쓴다.
WRITTEN_RULES: dict[int, tuple[str, ...]] = {4: (NO_SUCH_APT, TIES, OVER_FIFTY)}

# 두 실행에서 같아야 짝지을 수 있는 조건과, 달라도 되는 조건(프롬프트). 이름은 조건 파일의 same에 있는 것이다.
_MUST_MATCH = {"set": "세트", "questions_sha256": "문항 파일", "question_ids": "문항의 목록", "repeats": "회차 수"}
_PROMPT = ("prompt_version", "prompt_sha256")


@dataclass(frozen=True)
class Pair:
    """문항 하나를 두 실행이 맞힌 횟수."""

    question_id: str
    category: str
    base: int
    new: int
    rules: tuple[str, ...] = ()  # 이 문항이 묻는, 질문 글에 적지 않은 규칙의 이름

    @property
    def gain(self) -> int:
        return self.new - self.base


def cannot_pair(base: Mapping[str, Any], new: Mapping[str, Any]) -> str | None:
    """두 실행을 문항끼리 짝지을 수 없는 까닭. 지을 수 있으면 None. base와 new는 조건 파일의 same이다."""
    for name, label in _MUST_MATCH.items():
        if base[name] != new[name]:
            return f"두 실행의 {label}이(가) 달라 문항끼리 견줄 수 없습니다."
    if base["prompt_version"] > new["prompt_version"]:
        return "먼저 적은 실행의 프롬프트 판이 더 뒤의 판입니다. 고치기 전의 판으로 돌린 실행을 먼저 적습니다."
    return None


def other_differences(base: Mapping[str, Any], new: Mapping[str, Any]) -> list[str]:
    """프롬프트 밖에서 다른 조건의 이름과 값."""
    return [
        f"{name}(기준 실행 {base.get(name)!r}, 새 실행 {new.get(name)!r})"
        for name in {**base, **new}
        if name not in _PROMPT and base.get(name) != new.get(name)
    ]


def not_judged(base: Mapping[str, Any], new: Mapping[str, Any]) -> list[str]:
    """판정의 글을 적지 않는 까닭들. 비어 있으면 평가 계획이 판정하기로 한 견줌이다.

    판정하는 견줌은 하나다(v0.3 결정 5): 대표 모델로, 통과 기준을 두지 않은 시험 세트(v0.3의 새 문항)를 그 세트의 기본
    회차만큼 물은 두 실행이고, 프롬프트만 다르다.
    """
    reasons = []
    if not asks_test_questions(base["set"]) or base["set"] == PASS_SET:
        reasons.append("판의 차이를 판정하기로 한 세트(v0.3의 시험 문항)를 물은 실행이 아닙니다")
    elif base["repeats"] != REPEATS[base["set"]]:
        reasons.append(f"문항마다 {REPEATS[base['set']]}회씩 물은 실행이 아닙니다")
    if base["model"] != PASS_MODEL or new["model"] != PASS_MODEL:
        reasons.append(f"대표 모델({PASS_MODEL})의 두 실행이 아닙니다")
    if base["prompt_sha256"] == new["prompt_sha256"]:
        reasons.append("두 실행의 프롬프트가 같습니다")
    if other_differences(base, new):
        reasons.append("프롬프트 밖의 조건이 다릅니다")
    return reasons


def pair_up(base: Sequence[Graded], new: Sequence[Graded], repeats: int) -> tuple[list[Pair], list[str]]:
    """(견줄 문항들, 견주지 못하는 문항의 번호들). 두 실행 모두에서 repeats번을 다 채점한 문항만 견준다."""

    def wins(graded: Sequence[Graded]) -> dict[str, list[bool]]:
        found: dict[str, list[bool]] = {}
        for item in graded:
            right = found.setdefault(item.question.id, [])
            if item.counted:
                right.append(item.grade.correct)
        return found

    questions = {item.question.id: item.question for item in base}
    base_wins, new_wins = wins(base), wins(new)
    pairs, left_out = [], []
    for question_id, right in base_wins.items():
        other = new_wins.get(question_id, [])
        if len(right) == len(other) == repeats:
            question = questions[question_id]
            pairs.append(Pair(question_id, question.category, sum(right), sum(other), question.rules))
        else:
            left_out.append(question_id)
    return pairs, left_out


def rules_written(base_version: int, new_version: int) -> tuple[str, ...]:
    """프롬프트의 판 base_version에는 없고 new_version에는 적혀 있는 정답 규칙의 이름."""
    return tuple(
        name
        for version, names in sorted(WRITTEN_RULES.items())
        if base_version < version <= new_version
        for name in names
    )


def sign_test(more: int, fewer: int) -> Fraction:
    """양쪽 부호 검정의 p. X가 B(more + fewer, 1/2)를 따를 때 min(1, 2 × P(X ≤ min(more, fewer)))다."""
    trials = more + fewer
    tail = sum(comb(trials, k) for k in range(min(more, fewer) + 1))
    return min(Fraction(1), Fraction(2 * tail, 2**trials))


def rate_gain(pairs: Sequence[Pair], repeats: int) -> Fraction:
    """정답률의 차이(새 실행 - 기준 실행)."""
    return Fraction(sum(pair.gain for pair in pairs), len(pairs) * repeats)


def bootstrap_interval(
    pairs: Sequence[Pair], repeats: int, *, resamples: int = RESAMPLES, seed: int = SEED
) -> tuple[Fraction, Fraction]:
    """정답률의 차이의 95% 구간(백분위 방법). 문항을 그 수만큼 복원 추출해 차이를 다시 내는 일을 resamples번 한다.

    난수는 random()만 쓴다. Python이 판이 바뀌어도 같은 씨앗에서 같은 값을 내기로 한 것이 이 함수뿐이다. 합을 정수로
    세어 셈의 오차도 없다.
    """
    gains, size = [pair.gain for pair in pairs], len(pairs)
    draw = random.Random(seed).random
    totals = sorted(sum(gains[int(draw() * size)] for _ in range(size)) for _ in range(resamples))
    cut = int(resamples * TAIL)  # 양 끝에서 이만큼씩 버린다
    return Fraction(totals[cut], size * repeats), Fraction(totals[-1 - cut], size * repeats)


def verdict(more: int, fewer: int) -> str:
    """판정의 글(v0.3 결정 5의 두 문장과, 양쪽 검정이라 생기는 반대쪽 문장)."""
    if sign_test(more, fewer) >= ALPHA:
        return "차이를 가리지 못했다"
    return "고친 판이 더 많이 맞혔다" if more > fewer else "고친 판이 더 적게 맞혔다"


def _percent(part: int, whole: int) -> str:
    return f"{100 * part / whole:.1f}%"


def _points(value: Fraction) -> str:
    """%포인트로 적은 차이. 0이 아니면 부호를 붙인다."""
    rounded = round(float(100 * value), 1)
    return f"{rounded:+.1f}" if rounded else "0.0"


def _p(value: Fraction) -> str:
    return "0.0001 미만" if value < Fraction(1, 10_000) else f"{float(value):.4f}"


_GROUP_HEADER = ("문항", "기준 실행", "새 실행", "차이(%포인트)", "더 많이 맞은 문항", "더 적게 맞은 문항")


def _moves(pairs: Sequence[Pair]) -> tuple[int, int, int]:
    """(새 실행에서 더 많이 맞은 문항 수, 더 적게 맞은 문항 수, 같은 문항 수)"""
    more, fewer = sum(pair.gain > 0 for pair in pairs), sum(pair.gain < 0 for pair in pairs)
    return more, fewer, len(pairs) - more - fewer


def _group_row(name: str, items: Sequence[Pair], repeats: int) -> list[object]:
    """문항 묶음 하나의 줄. 머리는 _GROUP_HEADER다."""
    if not items:
        return [name, 0, "-", "-", "-", 0, 0]
    runs, (more, fewer, _) = len(items) * repeats, _moves(items)
    base = _percent(sum(pair.base for pair in items), runs)
    new = _percent(sum(pair.new for pair in items), runs)
    return [name, len(items), base, new, _points(rate_gain(items, repeats)), more, fewer]


def _written_rules_section(
    versions: tuple[int, int], graded: Sequence[Graded], pairs: Sequence[Pair], repeats: int
) -> list[str]:
    """프롬프트에 새로 적힌 규칙을 묻는 문항과 나머지를 나눠 센 절. 그런 문항이 없는 세트이면 적지 않는다."""
    written = rules_written(*versions)

    def asked(rules: Sequence[str]) -> bool:
        return any(rule in written for rule in rules)

    if not any(asked(item.question.rules) for item in graded):
        return []
    rows = [
        _group_row("적어 준 규칙을 묻는 문항", [pair for pair in pairs if asked(pair.rules)], repeats),
        _group_row("나머지 문항", [pair for pair in pairs if not asked(pair.rules)], repeats),
    ]
    return [
        "",
        "## 프롬프트에 적어 준 규칙을 묻는 문항과 나머지",
        "",
        *markdown_table(["묶음", *_GROUP_HEADER], rows),
        "",
        (
            f"적어 준 규칙은 새 실행의 프롬프트(판 {versions[1]})에 있고 기준 실행의 프롬프트(판 {versions[0]})에 없는 "
            f"정답 규칙입니다({', '.join(written)}). 두 묶음은 판정하지 않고 숫자만 적습니다."
        ),
    ]


def _kind_rows(pairs: Sequence[Pair], repeats: int) -> list[list[object]]:
    groups: dict[str, list[Pair]] = {}
    for pair in pairs:
        groups.setdefault(pair.question_id[0], []).append(pair)
    return [
        *(_group_row(f"{letter}. {items[0].category}", items, repeats) for letter, items in sorted(groups.items())),
        _group_row(f"**{ALL}**", pairs, repeats),
    ]


def _run_line(label: str, name: str, same: Mapping[str, Any], graded: Sequence[Graded]) -> str:
    shown = [item.record for item in graded]
    return (
        f"- {label} {name}: 모델 {same['model']}, 시스템 프롬프트 판 {same['prompt_version']} "
        f"(해시 {same['prompt_sha256'][:12]}), 실행한 커밋 {run_commits(shown)}, 문항을 시작한 때 {run_times(shown)}"
    )


def build_comparison(
    names: tuple[str, str],
    sames: tuple[Mapping[str, Any], Mapping[str, Any]],
    graded: tuple[Sequence[Graded], Sequence[Graded]],
    *,
    graded_at: tuple[str | None, bool],
    now: datetime,
    resamples: int = RESAMPLES,
    seed: int = SEED,
) -> str:
    """두 실행을 견준 글. names, sames, graded는 (기준 실행, 새 실행)의 이름, 조건 파일의 same, 채점 결과다.

    문항의 글과 답은 넣지 않고 번호와 횟수만 적는다. 그래서 시험 세트의 것도 저장소의 results/에 올릴 수 있다.
    """
    (base_name, new_name), (base_same, new_same), (base, new) = names, sames, graded
    repeats, ids = base_same["repeats"], base_same["question_ids"]
    pairs, left_out = pair_up(base, new, repeats)
    others, reasons = other_differences(base_same, new_same), not_judged(base_same, new_same)
    lines = [
        f"# 두 실행 견주기: {base_name}(기준 실행)과 {new_name}(새 실행)",
        "",
        f"- 만든 때: {now.astimezone(KST):%Y-%m-%d %H:%M} (한국 시간)",
        f"- 만든 명령: `python -m real_estate_qa_agent.evaluate compare {base_name} {new_name}`",
        (
            f"- 세트: {set_label(base_same['set'])}, {len(ids)}문항 × {repeats}회 "
            f"(문항 파일의 해시 {base_same['questions_sha256'][:12]})"
        ),
        _run_line("기준 실행", base_name, base_same, base),
        _run_line("새 실행", new_name, new_same, new),
        data_line(),
        f"- 프롬프트 밖에서 다른 조건: {', '.join(others) if others else '없음'}",
        f"- 채점한 커밋: {commit_label(*graded_at)}",
    ]
    if not pairs:
        lines += ["", f"**견줄 문항이 없습니다. {len(left_out)}문항 모두에 오류로 빠진 회차가 있습니다.**"]
        return "\n".join(lines) + "\n"
    more, fewer, same_number = _moves(pairs)
    p = sign_test(more, fewer)
    lines += ["", "## 판정", ""]
    if reasons:
        lines += ["판정하지 않습니다. 평가 계획이 판정하기로 한 견줌이 아니어서 숫자만 적습니다.", ""]
        lines += [f"- {reason}." for reason in reasons]
    else:
        compared = "0.05보다 작습니다" if p < ALPHA else "0.05보다 작지 않습니다"
        lines.append(f"**{verdict(more, fewer)}.** 부호 검정의 p는 {_p(p)}이고 {compared}.")
    versions = (base_same["prompt_version"], new_same["prompt_version"])
    lines += _written_rules_section(versions, base, pairs, repeats)
    lines += ["", "## 문항마다 맞은 횟수", ""]
    lines += markdown_table(
        ["", "문항"],
        [
            ["새 실행에서 더 많이 맞은 문항", more],
            ["새 실행에서 더 적게 맞은 문항", fewer],
            ["맞은 횟수가 같은 문항", same_number],
            ["오류로 빠진 회차가 있어 견주지 않은 문항", len(left_out)],
        ],
    )
    lines += [
        "",
        (
            f"부호 검정의 p는 {_p(p)}입니다(양쪽 검정, 이항 분포에서 그대로 셈한 값, 맞은 횟수가 같은 문항은 뺌). "
            f"문항마다 {repeats}번 가운데 맞은 횟수를 두 실행에서 견준 것입니다."
        ),
    ]
    if left_out:
        lines += ["", f"견주지 않은 문항: {', '.join(left_out)}"]
    runs = len(pairs) * repeats
    low, high = bootstrap_interval(pairs, repeats, resamples=resamples, seed=seed)
    lines += ["", "## 정답률", ""]
    lines += markdown_table(
        ["", "맞음", "채점한 실행", "정답률"],
        [
            ["기준 실행", (right := sum(pair.base for pair in pairs)), runs, _percent(right, runs)],
            ["새 실행", (right := sum(pair.new for pair in pairs)), runs, _percent(right, runs)],
        ],
    )
    lines += [
        "",
        (
            f"견준 {len(pairs)}문항에서 센 값입니다. 차이(새 실행 - 기준 실행)는 "
            f"{_points(rate_gain(pairs, repeats))}%포인트이고 95% 구간은 {_points(low)} ~ {_points(high)}%포인트입니다"
            f"(문항을 복원 추출해 {resamples:,}번 다시 셈한 부트스트랩의 백분위 구간, 씨앗 {seed})."
        ),
    ]
    lines += ["", "## 종류마다", ""]
    lines += markdown_table(["종류", *_GROUP_HEADER], _kind_rows(pairs, repeats))
    lines += ["", "종류마다의 차이는 판정하지 않고 숫자만 적습니다."]
    lines += ["", "## 맞은 횟수가 달라진 문항", ""]
    moved = [[pair.question_id, pair.base, pair.new] for pair in pairs if pair.gain]
    if moved:
        lines += markdown_table(["문항", "기준 실행", "새 실행"], moved)
    else:
        lines.append("맞은 횟수가 달라진 문항이 없습니다.")
    return "\n".join(lines) + "\n"
