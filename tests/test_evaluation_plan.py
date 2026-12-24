"""평가 계획 문서(docs/evaluation_v0.2.md)에 적은 값이 코드와 같은지 견준다.

계획은 시험 세트를 돌리기 전에 굳힌 것이다. 그 뒤에 코드가 달라지면 여기서 걸린다. v0.3에서 프롬프트나 도구, 채점
규칙을 고치기 시작하면 이 파일을 지운다. v0.2의 값은 태그 v0.2의 코드에 남는다.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from real_estate_qa_agent.evaluate import REPEATS, SETS, conditions
from real_estate_qa_agent.evaluate import __main__ as cli
from real_estate_qa_agent.evaluate.causes import CAUSES, causes_path
from real_estate_qa_agent.evaluate.conditions import build_conditions
from real_estate_qa_agent.evaluate.grade import FAILURE_LABELS
from real_estate_qa_agent.evaluate.summary import PASS_MODEL, PASS_REPEATS, pass_rows
from real_estate_qa_agent.model import DEFAULT_MODEL
from real_estate_qa_agent.pricing import price_of
from real_estate_qa_agent.prompt import load_prompt
from real_estate_qa_agent.questions import QUESTIONS_DIR, questions_path
from real_estate_qa_agent.questions.spec import load_questions
from real_estate_qa_agent.report import KST
from real_estate_qa_agent.sqltool import SqlLimits

PLAN = Path(__file__).resolve().parents[1] / "docs" / "evaluation_v0.2.md"
TEST_FILE = questions_path(QUESTIONS_DIR, SETS["test"])
COMMAND = "uv run python -m real_estate_qa_agent.evaluate "

# 실행할 때 정해지는 것(문항 번호의 목록, 커밋)과, 표가 아니라 글로 적은 것(Python과 PostgreSQL의 판).
NOT_IN_THE_TABLE = {"question_ids", "commit", "packages.python", "postgresql"}


def section(title: str) -> list[str]:
    """그 제목 아래의 줄들. 다음 제목 앞에서 끝난다."""
    _, _, rest = PLAN.read_text(encoding="utf-8").partition(f"\n## {title}\n")
    return rest.partition("\n## ")[0].splitlines()


def table(title: str) -> list[list[str]]:
    """그 제목 아래에 있는 표의 칸들. 머리와 구분선은 뺀다."""
    rows = [line.strip("|").split("|") for line in section(title) if line.startswith("|")]
    return [[cell.strip().strip("`") for cell in row] for row in rows[2:]]


def flat(values: Mapping[str, Any]) -> dict[str, str]:
    """조건 파일의 값을 표에 적은 모양으로: 묶음은 '묶음.이름'으로 펴고 해시는 앞 12자리만 남긴다."""
    cells: dict[str, str] = {}
    for name, value in values.items():
        if isinstance(value, dict):
            cells |= {f"{name}.{inner}": cell for inner, cell in flat(value).items()}
        else:
            cells[name] = value[:12] if name.endswith("_sha256") else str(value)
    return cells


def test_frozen_values_are_the_ones_the_code_uses(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(conditions, "git_state", lambda: ("a" * 40, False))
    same = build_conditions(
        set_name="test",
        questions_file=TEST_FILE,
        questions=[],
        repeats=REPEATS["test"],
        model=DEFAULT_MODEL,
        limits=SqlLimits(),
        prompt=load_prompt(),
        server="",
        now=datetime.now(KST),
    )["same"]
    used = {name: value for name, value in flat(same).items() if name not in NOT_IN_THE_TABLE}
    assert {row[0]: row[1] for row in table("굳힌 값")} == used


def test_numbers_of_questions_and_pass_criteria() -> None:
    sizes = Counter("여섯째" if q.id.startswith("F") else "앞 다섯" for q in load_questions(TEST_FILE))
    assert [row[1] for row in table("재는 것")] == [str(sizes["앞 다섯"]), str(sizes["여섯째"])]
    assert [row[:2] for row in table("통과 기준")] == [row[:2] for row in pass_rows([])]
    # 비율을 횟수로 바꿔 적은 것: 80%, 80%, 5%
    runs = [PASS_REPEATS * number for number in (sizes["앞 다섯"], sizes["여섯째"], sizes.total())]
    assert [row[2] for row in table("통과 기준")] == [
        f"{runs[0]}번 가운데 {runs[0] * 80 // 100}번 이상",
        f"{runs[1]}번 가운데 {runs[1] * 80 // 100}번 이상",
        f"{runs[2]}번 가운데 {runs[2] * 5 // 100}번 이하",
    ]


def test_names_of_failures_and_causes() -> None:
    assert ", ".join(FAILURE_LABELS.values()) in "\n".join(section("실패 갈래와 세부 원인"))
    assert tuple(row[0] for row in table("실패 갈래와 세부 원인")) == CAUSES
    assert f"`results/v0.2/{causes_path('<실행 이름>').name}`" in "\n".join(section("실패 갈래와 세부 원인"))


def test_commands_can_be_run_as_written() -> None:
    lines = [line for line in section("돌리는 순서") if line.startswith(COMMAND)]
    asked = [cli._parser().parse_args(line.removeprefix(COMMAND).split()) for line in lines]
    assert [args.command for args in asked] == ["run", "run", "grade", "grade"]
    first, second, *graded = asked
    assert (first.set, first.model, first.repeats) == ("test", PASS_MODEL, None)
    assert (second.set, second.model, second.repeats) == ("test", "claude-sonnet-5-6", None)
    price_of(second.model)  # 가격표에 없는 모델이면 오류가 난다
    assert [args.name for args in graded] == [first.name, second.name]
    assert {args.out for args in graded} == {Path("results/v0.2")}
