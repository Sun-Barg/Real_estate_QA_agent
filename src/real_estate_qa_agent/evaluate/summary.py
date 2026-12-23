"""채점 결과를 표로 옮긴다: 실행마다 한 줄(grades.jsonl)과 요약(summary.md).

둘 다 기록과 조건 파일에서 언제나 다시 만들 수 있고 손으로 고치지 않는다. 문항의 글, 정답, 도구가 돌려준 거래 행은
넣지 않는다(문항은 번호로만 적는다). 그래서 시험 세트의 것은 저장소의 results/에 올릴 수 있다.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from statistics import mean, median
from typing import Any

from .. import scope
from ..questions.spec import Question
from ..report import KST, markdown_table
from ..sqltool import SqlResult
from . import REPEATS
from .grade import FAILURE_LABELS, GROUNDING_LABELS, Failure, Grade, grade
from .runner import Job, Record, attempts, remaining

# 여섯째 범주(답하면 안 되거나 자료가 없는 질문)의 문항 번호는 F로 시작한다. status만 채점한다.
_STATUS_ONLY = "F"
# 통과 기준(결정 8). 시험 세트를 세 번 돌린 결과에만 적용한다.
PASS_REPEATS = REPEATS["test"]
PASS_CORRECT = 0.80
PASS_STATUS = 0.80
PASS_BROKEN = 0.05
BROKEN = (Failure.TRUNCATED, Failure.BAD_FORMAT, Failure.SCHEMA_FAILED, Failure.OTHER_STOP, Failure.CALL_LIMIT)


@dataclass(frozen=True)
class Graded:
    question: Question
    record: Record  # 채점한 기록. 오류 뒤에 다시 돌렸으면 다시 돌린 것이다
    grade: Grade

    @property
    def counted(self) -> bool:
        """정답률의 분모에 넣는지. 다시 돌려도 '오류'로 끝난 실행은 뺀다."""
        return self.grade.failure is not Failure.ERROR


def grade_all(jobs: Iterable[Job], records: Iterable[Record], rerun: Callable[[str], SqlResult]) -> list[Graded]:
    """돌린 것을 모두 채점한다. 아직 돌리지 않은 것은 빠진다."""
    done = attempts(records)
    return [
        Graded(job.question, done[job.key][-1], grade(job.question, done[job.key][-1], rerun))
        for job in jobs
        if job.key in done
    ]


def _tokens(record: Record) -> dict[str, int]:
    names = {
        "input": "input_tokens",
        "cache_write": "cache_creation_input_tokens",
        "cache_read": "cache_read_input_tokens",
        "output": "output_tokens",
    }
    usages = [call["usage"] for call in record["calls"] if call["usage"]]
    return {short: sum(usage.get(name) or 0 for usage in usages) for short, name in names.items()}


def grade_line(item: Graded) -> dict[str, Any]:
    """grades.jsonl의 한 줄."""
    record, result, answer = item.record, item.grade, item.record["answer"]
    return {
        "question_id": item.question.id,
        "category": item.question.category,
        "repeat": record["repeat"],
        "attempt": record["attempt"],
        "correct": result.correct,
        "failure": result.failure,
        "matched": result.matched,
        "extra_columns": result.extra_columns,
        "grounding": result.grounding,
        "outcome": record["outcome"],
        "detail": record["detail"],
        "models": sorted({str(call["model"]) for call in record["calls"] if call["error"] is None}),
        "model_calls": len(record["calls"]),
        "sql_calls": len(record["sql"]),
        "tokens": _tokens(record),
        "cost_usd": record["cost_usd"],
        "elapsed_s": record["elapsed_s"],
        "queries": [call["query"] for call in record["sql"]],
        "answer": {name: answer[name] for name in ("status", "sql", "columns", "rows")} if answer else None,
    }


def _percent(part: int, whole: int) -> str:
    return f"{100 * part / whole:.1f}%" if whole else "-"


def _score_rows(graded: Sequence[Graded]) -> list[list[object]]:
    """범주마다 한 줄, 그 아래 앞 다섯 범주의 합."""

    def row(name: str, items: Sequence[Graded]) -> list[object]:
        counted = [item for item in items if item.counted]
        correct = sum(item.grade.correct for item in counted)
        return [name, correct, len(counted), _percent(correct, len(counted)), len(items) - len(counted)]

    groups: dict[str, list[Graded]] = {}
    for item in graded:
        groups.setdefault(item.question.id[0], []).append(item)
    rows = [
        row(f"{letter}. {items[0].question.category}", items)
        for letter, items in sorted(groups.items())
        if letter != _STATUS_ONLY
    ]
    rows.append(row("**앞 다섯 범주 합**", [i for i in graded if i.question.id[0] != _STATUS_ONLY]))
    if _STATUS_ONLY in groups:
        only = groups[_STATUS_ONLY]
        rows.append(row(f"**{_STATUS_ONLY}. {only[0].question.category}**(status만)", only))
    return rows


def _split(graded: Iterable[Graded]) -> tuple[list[Graded], list[Graded]]:
    """분모에 드는 실행을 (앞 다섯 범주, 여섯째 범주)로 나눈다."""
    counted = [item for item in graded if item.counted]
    return (
        [item for item in counted if item.question.id[0] != _STATUS_ONLY],
        [item for item in counted if item.question.id[0] == _STATUS_ONLY],
    )


def _standard_error(items: Sequence[Graded]) -> str:
    """정답률의 표준오차 √(p(1-p)/n). 같은 문항을 되물은 것은 새 문항이 아니므로 n은 문항 수다."""
    questions = len({item.question.id for item in items})
    if not questions:
        return "-"
    p = sum(item.grade.correct for item in items) / len(items)
    return f"{100 * math.sqrt(p * (1 - p) / questions):.1f}%포인트({questions}문항)"


def pass_rows(graded: Sequence[Graded]) -> list[list[object]]:
    """통과 기준 셋의 판정(결정 8). 비율의 분모는 오류로 뺀 것을 뺀 실행 수다."""
    first_five, sixth = _split(graded)
    counted = first_five + sixth
    correct = sum(item.grade.correct for item in first_five)
    right_status = sum(item.grade.correct for item in sixth)
    broken = sum(item.grade.failure in BROKEN for item in counted)
    checks = (
        ("① 앞 다섯 범주의 정답률", correct, len(first_five), f"{PASS_CORRECT:.0%} 이상", PASS_CORRECT, True),
        ("② 여섯째 범주의 status 일치", right_status, len(sixth), f"{PASS_STATUS:.0%} 이상", PASS_STATUS, True),
        (
            f"③ {', '.join(FAILURE_LABELS[failure] for failure in BROKEN)}의 합",
            broken,
            len(counted),
            f"{PASS_BROKEN:.0%} 이하",
            PASS_BROKEN,
            False,
        ),
    )
    rows = []
    for name, part, whole, wanted, limit, at_least in checks:
        # 비율끼리 견주면 0.8이 이진수로 딱 떨어지지 않는다. 십진수로 곱해 견준다.
        bound = Decimal(str(limit)) * whole
        met = part >= bound if at_least else part <= bound
        verdict = "채점한 것이 없음" if not whole else "통과" if met else "못 미침"
        rows.append([name, wanted, f"{part}/{whole} ({_percent(part, whole)})", verdict])
    return rows


def _spread_rows(graded: Sequence[Graded], repeats: int) -> list[list[object]]:
    """문항마다 몇 번 맞았는지. 같은 문항의 답이 회차마다 갈리는 정도다."""
    right: Counter[str] = Counter()
    for item in graded:
        right[item.question.id] += item.grade.correct
    times = Counter(right.values())
    return [[f"{repeats}번 가운데 {n}번 맞음", times[n]] for n in range(repeats, -1, -1)]


def _question_rows(graded: Sequence[Graded], repeats: int) -> list[list[object]]:
    cells: dict[str, dict[int, str]] = {}
    cost: dict[str, float] = {}
    for item in graded:
        shown = "맞음" if item.grade.correct else FAILURE_LABELS[item.grade.failure]
        marks = []
        if item.grade.grounding is not None:
            marks.append(f"근거 {GROUNDING_LABELS[item.grade.grounding]}")
        if item.grade.extra_columns:
            marks.append(f"남는 열 {item.grade.extra_columns}")
        if marks:
            shown += f" ({', '.join(marks)})"
        cells.setdefault(item.question.id, {})[item.record["repeat"]] = shown
        cost[item.question.id] = cost.get(item.question.id, 0.0) + item.record["cost_usd"]
    return [
        [question_id, *(by_repeat.get(n, "아직") for n in range(1, repeats + 1)), f"{cost[question_id]:.4f}"]
        for question_id, by_repeat in cells.items()
    ]


def _spending(graded: Sequence[Graded]) -> list[str]:
    """실행 하나의 비용, 시간, 요청 수, 토큰."""
    lines = [grade_line(item) for item in graded if item.counted]
    if not lines:
        return []

    def row(name: str, values: Sequence[float], digits: int) -> list[object]:
        four = (sum(values), mean(values), median(values), max(values))
        return [name, *(f"{value:,}" if isinstance(value, int) else f"{value:,.{digits}f}" for value in four)]

    rows = [
        row("비용(달러)", [line["cost_usd"] for line in lines], 4),
        row("걸린 시간(초)", [line["elapsed_s"] for line in lines], 1),
        row("모델 요청", [line["model_calls"] for line in lines], 1),
        row("SQL 실행", [line["sql_calls"] for line in lines], 1),
        row("입력 토큰(캐시 밖)", [line["tokens"]["input"] for line in lines], 0),
        row("캐시에 쓴 토큰", [line["tokens"]["cache_write"] for line in lines], 0),
        row("캐시에서 읽은 토큰", [line["tokens"]["cache_read"] for line in lines], 0),
        row("출력 토큰", [line["tokens"]["output"] for line in lines], 0),
    ]
    first_calls = [item.record["calls"][0] for item in graded if item.counted]
    hits = sum(bool((call["usage"] or {}).get("cache_read_input_tokens")) for call in first_calls)
    return [
        *markdown_table(["실행 하나마다", "합", "평균", "중앙값", "최대"], rows),
        "",
        f"첫 요청에서 이미 캐시를 읽은 실행은 {len(first_calls)}개 가운데 {hits}개입니다"
        "(앞 문항이 쓴 5분 캐시가 이어진 것).",
    ]


def _estimate(graded: Sequence[Graded], spent_total: Decimal, total_limit: Decimal) -> list[str]:
    """이 실행의 평균으로 어림한 dev와 시험 세트의 비용."""
    costs = [item.record["cost_usd"] for item in graded if item.counted]
    seconds = [item.record["elapsed_s"] for item in graded if item.counted]
    if not costs:
        return []
    lines = ["", "## 비용 어림", ""]
    for name, times in (("dev 24문항 한 번", 24), ("시험 60문항 세 번", 180)):
        lines.append(
            f"- {name}: {mean(costs):.4f}달러 × {times} = {mean(costs) * times:.2f}달러, "
            f"{mean(seconds):.1f}초 × {times} = {mean(seconds) * times / 60:.0f}분"
        )
    return [
        *lines,
        f"- v0.2에 지금까지 쓴 돈은 {spent_total:.2f}달러이고 상한은 {total_limit}달러입니다.",
        "",
        f"이 실행 {len(costs)}개의 평균을 그대로 곱한 것입니다. 문항마다 비용이 다르므로 실제와 다를 수 있습니다.",
    ]


def _heading(name: str, same: Mapping[str, Any], shown: Sequence[Record], state: str, now: datetime) -> list[str]:
    """이 숫자가 나온 조건. same은 조건 파일에서 이어 할 때 견주는 부분이고, shown은 때와 커밋을 적을 기록이다."""
    limits, ids = same["sql_limits"], same["question_ids"]
    started = sorted(datetime.fromisoformat(record["started_at"]) for record in shown)
    commits = dict.fromkeys(
        (record["commit"] or "모름") + ("(커밋하지 않은 변경 있음)" if record["uncommitted"] else "")
        for record in shown
    )
    packages = ", ".join(f"{package} {number}" for package, number in same["packages"].items())
    return [
        f"# 평가 결과: {name}",
        "",
        f"- 만든 때: {now.astimezone(KST):%Y-%m-%d %H:%M} (한국 시간)",
        f"- 만든 명령: `python -m real_estate_qa_agent.evaluate grade {name}`",
        f"- 세트: {same['set']}, {len(ids)}문항 × {same['repeats']}회 = {len(ids) * same['repeats']}번 "
        f"(문항 파일의 해시 {same['questions_sha256'][:12]})",
        f"- 문항을 시작한 때: 처음 {started[0]:%Y-%m-%d %H:%M}, 마지막 {started[-1]:%Y-%m-%d %H:%M}",
        f"- 모델: {same['model']}, effort {same['effort']}, max_tokens {same['max_tokens']:,}",
        f"- 시스템 프롬프트: 판 {same['prompt_version']} (해시 {same['prompt_sha256'][:12]})",
        f"- SQL 도구의 제한: {limits['statement_timeout_ms'] / 1000:g}초, {limits['max_rows']}행, "
        f"질문 하나에 {limits['max_calls']}번",
        f"- 데이터: {scope.REGION_LABEL}, 계약월 {scope.FIRST_MONTH} ~ {scope.LAST_MONTH}, {scope.FETCHED_ON}에 받음",
        f"- 커밋: {', '.join(commits)}",
        f"- 판: {packages}, PostgreSQL {same['postgresql']}",
        "",
        state,
    ]


def _spent_and_halts(records: Sequence[Record]) -> list[str]:
    """이 실행에 쓴 돈과 실행 전체를 멈춘 까닭. 시도로 세지 않은 기록까지 센다."""
    spent = sum((Decimal(str(record["cost_usd"])) for record in records), Decimal(0))
    halts = [record["halt"]["why"] for record in records if record["halt"]]
    lines = [
        f"이 실행에 쓴 돈은 모두 {spent:.4f}달러입니다"
        "(시도로 세지 않은 것까지). 응답의 토큰 수에 가격표를 곱한 값이고 청구서가 아닙니다.",
    ]
    if halts:
        lines += ["", f"실행 전체를 멈춘 일이 {len(halts)}번 있었습니다.", "", *(f"- {why}" for why in halts)]
    return lines


def build_summary(
    name: str,
    conditions: Mapping[str, Any],
    jobs: Sequence[Job],
    records: Sequence[Record],
    graded: Sequence[Graded],
    *,
    spent_total: Decimal,
    total_limit: Decimal,
    now: datetime,
) -> str:
    set_name, repeats = conditions["same"]["set"], conditions["same"]["repeats"]
    fresh, failed_once = remaining(jobs, records)
    left = len(fresh) + len(failed_once)
    first_five, sixth = _split(graded)
    failures = Counter(item.grade.failure for item in graded if item.grade.failure)
    grounded = Counter(item.grade.grounding for item in graded if item.grade.grounding)

    if not graded:  # 키나 결제의 오류, 다른 모델의 응답으로 첫 문항에서 멈춘 실행
        state = f"**채점한 실행이 없습니다. 기록 {len(records)}줄은 모두 실행을 멈춘 일에 걸려 시도로 세지 않습니다.**"
        lines = [*_heading(name, conditions["same"], records, state, now), "", *_spent_and_halts(records)]
        return "\n".join(lines) + "\n"
    state = "모두 끝난 실행입니다."
    if left:
        state = f"**아직 {left}번이 남은 실행입니다. 아래 숫자는 지금까지 돌린 것만 센 것입니다.**"
    lines = _heading(name, conditions["same"], [item.record for item in graded], state, now)
    lines += ["", "## 정답률", ""]
    lines += markdown_table(["범주", "맞음", "채점한 실행", "정답률", "오류로 뺀 실행"], _score_rows(graded))
    lines += [
        "",
        f"표준오차는 앞 다섯 범주 {_standard_error(first_five)}, 여섯째 범주 {_standard_error(sixth)}입니다. "
        "√(p(1-p)/n)로 어림했고 n은 문항 수입니다. 정답률이 0%나 100%에 가까우면 이 어림은 너무 작게 나옵니다.",
    ]
    if set_name == "test":
        lines += ["", "## 통과 기준", ""]
        if repeats == PASS_REPEATS and not left:
            lines += markdown_table(["기준", "정한 값", "결과", "판정"], pass_rows(graded))
        else:
            lines.append(f"시험 세트를 {PASS_REPEATS}회 모두 돌린 뒤에 판정합니다.")
    lines += ["", "## 실패 갈래", ""]
    lines += markdown_table(["갈래", "실행"], [[label, failures[kind]] for kind, label in FAILURE_LABELS.items()])
    again = sum(item.record["attempt"] > 1 for item in graded)
    lines += [
        "",
        f"처음에 오류로 끝나 한 번 다시 돌린 실행은 {again}번, "
        f"아직 다시 돌리지 않은 실행은 {len(failed_once)}번입니다.",
    ]
    lines += ["", "## 근거 일치", ""]
    lines += markdown_table(
        ["답의 표와 답에 적힌 SQL의 결과", "실행", "비율"],
        [
            [label, grounded[kind], _percent(grounded[kind], sum(grounded.values()))]
            for kind, label in GROUNDING_LABELS.items()
        ],
    )
    lines += ["", "status가 '답함'인 답만 셉니다. 맞았는지와는 다른 숫자입니다."]
    if repeats > 1:
        lines += ["", "## 회차마다 갈린 정도", ""]
        lines += markdown_table(["", "문항"], _spread_rows(graded, repeats))
    lines += ["", "## 문항마다", ""]
    lines += markdown_table(
        ["문항", *(f"{n}회차" for n in range(1, repeats + 1)), "비용(달러)"], _question_rows(graded, repeats)
    )
    lines += ["", "## 비용과 시간", "", *_spending(graded), "", *_spent_and_halts(records)]
    if set_name != "test":
        lines += _estimate(graded, spent_total, total_limit)
    return "\n".join(lines) + "\n"
