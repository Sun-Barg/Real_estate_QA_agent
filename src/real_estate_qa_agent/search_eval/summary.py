"""채점 결과의 줄과 요약 글.

요약에는 문항의 글과 번호를 넣지 않고 수만 적는다. 문항마다의 것은 채점 결과의 줄(grade_line)에 있고, 거기에도 질문의
글은 없다. 판정의 글은 시험에만 적는다. dev는 방법과 설정을 고른 질문이라 그 차이는 우연히 높았던 것을 골랐을 때의
몫까지 들어 있어, p와 구간을 적지 않고 숫자만 적는다.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from fractions import Fraction
from itertools import combinations, pairwise
from typing import Any

from ..evaluate.summary import commit_label
from ..report import KST, markdown_table
from ..search_questions import SET_VERSION
from ..search_questions.spec import SOURCES, ArticleKey
from . import EMBEDDING, HYBRID, KEYWORD, compare, method_name
from .compare import ALPHA, RESAMPLES, SEED, Judged, better_single, gap, judge, method_for_v1
from .metrics import CUTOFFS, MAIN_CUTOFF, NDCG_CUTOFF, Graded, mean_ndcg, mean_recall
from .rankings import TOP
from .runs import CONDITIONS, Run

# 질문의 낱말 가운데 정답 조문에도 있는 것의 비율을 나누는 자리. 평가 계획을 굳힐 때 dev의 분포를 보고 정한다.
OVERLAP_EDGES = (Fraction(1, 4), Fraction(1, 2))

_SPLITS = {"dev": "dev", "test": "시험"}
Grades = Mapping[str, Sequence[Graded]]


def grade_line(method: str, item: Graded) -> dict[str, Any]:
    """채점 결과의 한 줄. recall은 found를 정답의 수(answers의 길이)로 나눈 값이다."""
    return {
        "question_id": item.question.id,
        "method": method,
        "answers": [
            {"law_id": answer.law_id, "jo": answer.jo, "rank": rank}
            for answer, rank in zip(item.question.answers, item.ranks, strict=True)
        ],
        "found": {str(cutoff): item.found(cutoff) for cutoff in CUTOFFS},
        f"ndcg{NDCG_CUTOFF}": round(item.ndcg, 6),
    }


def percent(value: Fraction) -> str:
    return f"{100 * float(value):.1f}%"


def points(value: Fraction) -> str:
    """%포인트로 적은 차이. 0이 아니면 부호를 붙인다."""
    rounded = round(100 * float(value), 1)
    return f"{rounded:+.1f}" if rounded else "0.0"


def p_text(value: Fraction) -> str:
    return "0.0001 미만" if value < Fraction(1, 10_000) else f"{float(value):.4f}"


def _per_method(graded: Grades, cell: Callable[[Sequence[Graded]], object]) -> list[object]:
    return [cell(ours) for ours in graded.values()]


def _names(graded: Grades) -> list[str]:
    return [method_name(method) for method in graded]


# ---- 조건


def _heading(run: Run, *, graded_at: tuple[str | None, bool], now: datetime) -> list[str]:
    conditions, questions = run.conditions, run.questions
    sources = Counter(question.source for question in questions)
    sizes = [len(question.answers) for question in questions]
    laws = list(run.laws.values())
    packages = ", ".join(f"{name} {number}" for name, number in conditions["packages"].items())
    lines = [
        f"# 법령 검색의 채점: {run.name}",
        "",
        f"- 만든 때: {now.astimezone(KST):%Y-%m-%d %H:%M} (한국 시간)",
        f"- 만든 명령: `python -m real_estate_qa_agent.search_eval grade {run.name}`",
        (
            f"- 질문: {SET_VERSION}의 {_SPLITS[run.split]} {len(questions)}문항"
            f"({', '.join(f'{SOURCES[source]} {number}' for source, number in sources.items())}). "
            f"질문 파일의 해시 {conditions['questions_sha256'][:12]}"
        ),
        f"- 정답 조문: {sum(sizes)}개(문항마다 {min(sizes)} ~ {max(sizes)}개)",
        (
            f"- 검색한 법령: {len(laws)}개, 조문 {sum(law.articles for law in laws):,}개"
            f"(법령마다의 시행일과 조문 수는 `{run.name}_{CONDITIONS}`에 있음)"
        ),
        (
            f"- 검색을 시작한 때와 커밋: {datetime.fromisoformat(conditions['started_at']).astimezone(KST):%Y-%m-%d %H:%M}, "
            f"{commit_label(conditions['commit'], conditions['uncommitted'])}"
        ),
        f"- 채점한 커밋: {commit_label(*graded_at)}",
        f"- 판: {packages or '적지 않음'}",
        "- 방법의 설정:",
    ]
    for method in run.rankings:
        settings = ", ".join(f"{name} {value}" for name, value in conditions["methods"][method].items())
        lines.append(f"  - {method_name(method)}(`{method}`): {settings or '적지 않음'}")
    return lines


# ---- 지표


def _metric_rows(graded: Grades) -> list[list[object]]:
    rows = [
        [method_name(method), *(percent(mean_recall(ours, cutoff)) for cutoff in CUTOFFS), f"{mean_ndcg(ours):.3f}"]
        for method, ours in graded.items()
    ]
    # 정답이 여럿인 문항이 있으면 recall@1은 1이 될 수 없다. 정답을 모두 맨 위에 둔 순위의 값을 함께 적는다.
    ours = next(iter(graded.values()))
    best = [Graded(item.question, tuple(range(1, len(item.ranks) + 1))) for item in ours]
    highest = [percent(mean_recall(best, cutoff)) for cutoff in CUTOFFS]
    return [*rows, ["(있을 수 있는 가장 높은 값)", *highest, f"{mean_ndcg(best):.3f}"]]


def _metrics(graded: Grades) -> list[str]:
    header = [f"recall@{cutoff}" if cutoff != MAIN_CUTOFF else f"**recall@{cutoff}**" for cutoff in CUTOFFS]
    return [
        "",
        "## 지표",
        "",
        *markdown_table(["방법", *header, f"nDCG@{NDCG_CUTOFF}"], _metric_rows(graded)),
        "",
        (
            f"recall@k는 정답 조문 가운데 위 k개에 든 비율을 문항마다 셈해 평균한 값입니다. 주 지표는 recall@{MAIN_CUTOFF}"
            "이고 나머지는 함께 적기만 합니다."
        ),
    ]


# ---- 판정


def not_judged(run: Run) -> list[str]:
    """판정의 글을 적지 않는 까닭들. 비어 있으면 평가 계획이 판정하기로 한 실행이다."""
    if run.split != "test":
        return ["dev는 방법과 설정을 고르는 데 쓴 질문입니다"]
    reasons = []
    if compare.HYBRID_BASELINE is None:
        reasons.append("하이브리드와 견줄 쪽을 평가 계획에서 아직 정하지 않았습니다")
    if run.conditions["commit"] is None or run.conditions["uncommitted"]:
        reasons.append("커밋하지 않은 변경이 있는 코드로 검색한 실행입니다")
    return reasons


def _judged_row(item: Judged) -> list[object]:
    low, high = item.interval
    return [
        f"{method_name(item.gap.new)} - {method_name(item.gap.base)}",
        points(item.gap.mean),
        f"{points(low)} ~ {points(high)}",
        item.gap.higher,
        item.gap.lower,
        p_text(item.p),
        p_text(item.adjusted),
        f"**{item.verdict}**",
    ]


def _score(graded: Grades, method: str) -> str:
    return f"{method_name(method)} {percent(mean_recall(graded[method]))}"


def _why_single(graded: Grades) -> str:
    """키워드와 임베딩 가운데 하나를 고른 까닭(compare.better_single의 규칙)."""
    keyword, embedding = graded[KEYWORD], graded[EMBEDDING]
    if mean_recall(keyword) != mean_recall(embedding):
        scores = f"{_score(graded, KEYWORD)}, {_score(graded, EMBEDDING)}"
        return f"recall@{MAIN_CUTOFF}이 높은 쪽입니다({scores})"
    if mean_ndcg(keyword) != mean_ndcg(embedding):
        scores = f"키워드 {mean_ndcg(keyword):.3f}, 임베딩 {mean_ndcg(embedding):.3f}"
        return f"recall@{MAIN_CUTOFF}이 같아 nDCG@{NDCG_CUTOFF}이 높은 쪽입니다({scores})"
    return f"recall@{MAIN_CUTOFF}과 nDCG@{NDCG_CUTOFF}이 모두 같아 모델을 부르지 않는 키워드입니다"


def _verdicts(graded: Grades, baseline: str) -> list[str]:
    first, hybrid = judge(graded, baseline)
    chosen = method_for_v1(hybrid, graded)
    against = f"하이브리드가 {method_name(baseline)}보다"
    if chosen == HYBRID:
        reason = f"{against} 유의하게 높고 셋 가운데 recall@{MAIN_CUTOFF}이 가장 높습니다."
    else:
        why_not = f"{against} 유의하게 높지 않아"
        if hybrid.new_is_higher:
            scores = f"{_score(graded, HYBRID)}, {_score(graded, chosen)}"
            why_not = f"{against} 유의하게 높지만 {method_name(chosen)}보다 높지는 않아({scores})"
        reason = f"{why_not} 키워드와 임베딩 가운데 골랐습니다. {_why_single(graded)}."
    header = ["견줌", "차이(%포인트)", "95% 구간", "앞이 높은 문항", "앞이 낮은 문항", "p", "보정한 p", "판정"]
    return [
        "",
        "## 판정",
        "",
        *markdown_table(header, [_judged_row(item) for item in (first, hybrid)]),
        "",
        (
            f"차이는 앞에 적은 방법의 recall@{MAIN_CUTOFF}에서 뒤에 적은 방법의 것을 뺀 값입니다. p는 문항마다의 차이의 "
            "부호를 뒤집는 모든 경우를 센 순열 검정(양쪽)이고, 보정한 p는 두 판정을 Holm 방법으로 보정한 값입니다. "
            f"보정한 p가 {float(ALPHA)}보다 작으면 차이가 있다고 봅니다. 구간은 문항을 복원 추출해 {RESAMPLES:,}번 다시 셈한 "
            f"부트스트랩의 백분위 구간(씨앗 {SEED})이고 판정에는 쓰지 않습니다."
        ),
        "",
        f"v1.0에 붙일 방법: **{method_name(chosen)}**. {reason}",
    ]


def _verdict_section(run: Run, graded: Grades) -> list[str]:
    reasons = not_judged(run)
    if not reasons:
        return _verdicts(graded, str(compare.HYBRID_BASELINE))
    lines = ["", "## 판정", "", "판정하지 않고 숫자만 적습니다.", "", *(f"- {reason}." for reason in reasons)]
    if run.split == "dev" and {KEYWORD, EMBEDDING} <= graded.keys():
        lines += [
            "",
            f"시험에서 하이브리드와 견줄 쪽: **{method_name(better_single(graded))}**. {_why_single(graded)}.",
        ]
    return lines


def _pairs(run: Run, graded: Grades) -> list[str]:
    """방법 둘씩, 한쪽이 더 많이 찾은 문항의 수(dev에서만). 문항 수를 정할 때 가정한 비율과 견주는 데 쓴다.

    시험의 요약에는 적지 않는다. 판정하기로 한 두 견줌의 것은 판정의 표에 있고, 나머지 하나까지 적으면 판정하지 않기로
    한 견줌의 유의함을 읽는 쪽이 따로 셈하게 된다.
    """
    named = [name for name in (KEYWORD, EMBEDDING, HYBRID) if name in graded]
    if run.split != "dev" or len(named) < 2:
        return []
    rows = []
    for base, new in combinations(named, 2):
        found, size = gap(graded, base, new), len(graded[base])
        rows.append(
            [
                f"{method_name(new)} - {method_name(base)}",
                points(found.mean),
                f"{found.higher} ({percent(Fraction(found.higher, size))})",
                f"{found.lower} ({percent(Fraction(found.lower, size))})",
                size - found.higher - found.lower,
            ]
        )
    header = ["견줌", "차이(%포인트)", "앞이 높은 문항", "앞이 낮은 문항", "같은 문항"]
    return ["", f"## 둘씩 견준 recall@{MAIN_CUTOFF}", "", *markdown_table(header, rows)]


# ---- 나누어 본 숫자


def _by_source(graded: Grades) -> list[str]:
    def only(source: str) -> Grades:
        return {name: [item for item in ours if item.question.source == source] for name, ours in graded.items()}

    rows = []
    for source, label in SOURCES.items():
        ours = only(source)
        size = len(next(iter(ours.values())))
        if size:
            rows.append([label, size, *_per_method(ours, lambda items: percent(mean_recall(items)))])
    return [
        "",
        f"### 질문의 출처마다의 recall@{MAIN_CUTOFF}",
        "",
        *markdown_table(["출처", "문항", *_names(graded)], rows),
    ]


def _answer_rows(graded: Grades, groups: Sequence[tuple[str, Callable[[str, ArticleKey], bool]]]) -> list[list[object]]:
    """정답 조문을 묶음으로 나눠, 방법마다 위 10개에 든 것의 수를 센다."""
    rows = []
    for label, belongs in groups:

        def found(items: Sequence[Graded], belongs: Callable[[str, ArticleKey], bool] = belongs) -> list[bool]:
            return [
                rank is not None and rank <= MAIN_CUTOFF
                for item in items
                for answer, rank in zip(item.question.answers, item.ranks, strict=True)
                if belongs(item.question.id, answer)
            ]

        size = len(found(next(iter(graded.values()))))
        rows.append([label, size, *_per_method(graded, lambda items, found=found: sum(found(items)))])
    return rows


def _by_law(run: Run, graded: Grades) -> list[str]:
    asked = Counter(answer.law_id for question in run.questions for answer in question.answers)
    laws = run.laws
    in_order = sorted(asked, key=lambda law_id: (-asked[law_id], laws[law_id].name))
    groups = [(laws[law_id].name, lambda _, answer, law_id=law_id: answer.law_id == law_id) for law_id in in_order]
    return [
        "",
        f"### 법령마다 위 {MAIN_CUTOFF}개에 든 정답 조문의 수",
        "",
        *markdown_table(["법령", "정답 조문", *_names(graded)], _answer_rows(graded, groups)),
    ]


def _share(words: int, shared: int) -> Fraction:
    return Fraction(shared, words) if words else Fraction(0)


def _overlap_groups(run: Run) -> list[tuple[str, Callable[[str, ArticleKey], bool]]]:
    edges = [Fraction(0), *OVERLAP_EDGES, None]
    groups = []
    for low, high in pairwise(edges):
        label = " ".join([*([f"{low} 이상"] if low else []), *([f"{high} 미만"] if high is not None else [])])

        def belongs(question_id: str, answer: ArticleKey, low: Fraction = low, high: Fraction | None = high) -> bool:
            overlap = run.overlaps[question_id, answer]
            share = _share(overlap.words, overlap.shared)
            return low <= share and (high is None or share < high)

        groups.append((label, belongs))
    return groups


def _by_overlap(run: Run, graded: Grades) -> list[str]:
    shares = sorted(_share(overlap.words, overlap.shared) for overlap in run.overlaps.values())
    quarters = [shares[int(len(shares) * part)] for part in (Fraction(1, 4), Fraction(1, 2), Fraction(3, 4))]
    return [
        "",
        f"### 낱말이 겹치는 정도마다 위 {MAIN_CUTOFF}개에 든 정답 조문의 수",
        "",
        *markdown_table(["겹친 비율", "정답 조문", *_names(graded)], _answer_rows(graded, _overlap_groups(run))),
        "",
        (
            "겹친 비율은 질문의 서로 다른 낱말 가운데 그 정답 조문에도 있는 것의 비율입니다. 가장 낮은 것이 "
            f"{float(shares[0]):.2f}, 아래에서 4분의 1씩 나눈 자리가 {', '.join(f'{float(part):.2f}' for part in quarters)}, "
            f"가장 높은 것이 {float(shares[-1]):.2f}입니다."
        ),
    ]


def _shape(run: Run) -> list[str]:
    """순위가 짧거나 동점이 많으면 숫자가 줄을 세우는 규칙에 기댄 것일 수 있다. 얼마나 그런지 적는다."""
    rows = [
        [
            method_name(method),
            sum(not ranking.ranked for ranking in rankings),
            sum(len(ranking.ranked) < TOP for ranking in rankings),
            sum(ranking.tied_after(MAIN_CUTOFF) for ranking in rankings),
        ]
        for method, rankings in run.rankings.items()
    ]
    header = [
        "방법",
        "찾은 것이 없는 문항",
        f"{TOP}개를 채우지 못한 문항",
        f"{MAIN_CUTOFF}번째와 {MAIN_CUTOFF + 1}번째의 점수가 같은 문항",
    ]
    return ["", "## 순위의 모양", "", *markdown_table(header, rows)]


def build_summary(run: Run, graded: Grades, *, graded_at: tuple[str | None, bool], now: datetime) -> str:
    lines = [
        *_heading(run, graded_at=graded_at, now=now),
        *_metrics(graded),
        *_verdict_section(run, graded),
        *_pairs(run, graded),
        "",
        "## 나누어 본 숫자",
        "",
        "나누면 문항이 적어져 차이를 말할 수 없습니다. 판정하지 않고 숫자만 적습니다.",
        *_by_source(graded),
        *_by_law(run, graded),
        *_by_overlap(run, graded),
        *_shape(run),
    ]
    return "\n".join(lines) + "\n"
