"""가짜 답 시험의 시험: 성한 채점기는 지나가고, 문항이나 채점기가 잘못되면 어디가 잘못됐는지 번호로 알리는지.

SQL은 실제 DB에서 돈다(정답 SQL이 값을 바로 적은 것이라 표가 비어 있어도 된다).
"""

from __future__ import annotations

import logging
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from conftest import AgentDb
from fake_set import make_question, small_set

from real_estate_qa_agent.evaluate import grade, selfcheck
from real_estate_qa_agent.evaluate.grade import Grounding
from real_estate_qa_agent.evaluate.selfcheck import make_trials
from real_estate_qa_agent.graph import Agent
from real_estate_qa_agent.questions.spec import Question, Trap
from real_estate_qa_agent.sqltool import SqlLimits, SqlTool


@pytest.fixture
def tool(agent_db: AgentDb) -> SqlTool:
    return SqlTool(agent_db.agent)


def test_healthy_grader_passes_and_leaves_no_trace(
    tool: SqlTool, runs_dir: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    counts, problems = selfcheck.selfcheck(small_set(), tool)
    assert problems == []
    assert counts == {"정답": 6, "빈 답": 6, "상수 답": 6, "함정 답 1": 5, "함정 답 2": 1}
    assert not runs_dir.exists()  # 가짜 실행이 쓴 돈의 기록에 섞이지 않는다
    assert caplog.text == ""  # 문항마다 찍는 줄이 진짜 실행의 줄과 섞이지 않는다


def test_trials_say_what_the_decision_says() -> None:
    """정답은 맞아야 하고 나머지는 모두 틀려야 한다(결정 7)."""
    trials = {trial.name: (trial.correct, trial.grounded) for trial in make_trials(small_set())}
    assert trials == {
        "정답": (True, True),
        "빈 답": (False, False),
        "상수 답": (False, False),
        "함정 답 1": (False, True),
        "함정 답 2": (False, True),
    }


def test_constant_answer_has_the_shape_of_the_right_one() -> None:
    """크기가 다르면 값을 견주기 전에 틀린 것이 되어, 값을 견주는 부분을 시험하지 못한다."""
    constant = next(trial for trial in make_trials(small_set()) if trial.name == "상수 답")
    assert constant.scripts["B01"].table([]) == [[1, 1], [1, 1]]
    assert constant.scripts["F01"].table([]) == [[1]]


def changed(question_id: str, **values: Any) -> list[Question]:
    return [replace(question, **values) if question.id == question_id else question for question in small_set()]


@pytest.mark.parametrize(
    ("questions", "problem"),
    [
        (changed("A01", rows=((1235,),)), "정답, A01: 틀렸다고 채점했습니다."),
        (
            changed("A01", traps=(Trap("정답과 같은 함정", "SELECT 1234 AS n"),)),
            "함정 답 1, A01: 맞았다고 채점했습니다.",
        ),
        ([make_question("A01", rows=((1,),), sql="SELECT 1 AS n")], "상수 답, A01: 맞았다고 채점했습니다."),
        # 정답 표가 비어 있으면 맞은 답을 가릴 수 없다. 그런 문항은 '정답'에서 걸린다.
        ([make_question("A01", rows=(), sql="SELECT 1 AS n WHERE false")], "정답, A01: 틀렸다고 채점했습니다."),
    ],
)
def test_bad_question_is_named(tool: SqlTool, questions: list[Question], problem: str) -> None:
    assert problem in selfcheck.selfcheck(questions, tool)[1]


def test_grader_that_accepts_anything_is_caught(tool: SqlTool, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(grade, "same_table", lambda *args: True)
    problems = selfcheck.selfcheck(small_set(), tool)[1]
    assert sum("맞았다고" in problem for problem in problems) == 13  # 앞 다섯 범주 넷의 빈 답, 상수 답, 함정 답 다섯
    assert not any("정답, " in problem for problem in problems)


def test_grader_that_accepts_nothing_is_caught(tool: SqlTool, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(grade, "same_table", lambda *args: False)
    problems = selfcheck.selfcheck(small_set(), tool)[1]
    assert problems == [f"정답, {i}: 틀렸다고 채점했습니다." for i in ("A01", "A02", "B01", "D01")]


@pytest.mark.parametrize(("always", "caught"), [(Grounding.EXACT, 12), (Grounding.MISMATCH, 10)])
def test_grounding_that_never_changes_is_caught(
    tool: SqlTool, monkeypatch: pytest.MonkeyPatch, always: Grounding, caught: int
) -> None:
    """언제나 일치라고 하면 빈 답과 상수 답 12개에서, 언제나 다르다고 하면 정답 넷과 함정 답 여섯에서 걸린다."""
    monkeypatch.setattr(grade, "grounding", lambda *args: always)
    problems = selfcheck.selfcheck(small_set(), tool)[1]
    wanted = sum(f"근거를 '{always.value}'로 봤습니다" in problem for problem in problems)
    assert (wanted, len(problems)) == (caught, caught)


def test_run_that_never_reaches_an_answer_is_caught(tool: SqlTool, monkeypatch: pytest.MonkeyPatch) -> None:
    """실행기나 그래프가 망가져 답이 나오지 않으면, 빈 답이 '틀렸다'고 나온 것을 성한 것으로 세지 않는다."""
    limits = SqlLimits(max_calls=0)  # SQL을 한 번도 돌리지 못하게 한다
    problems = selfcheck.selfcheck(small_set(), SqlTool(tool._conn, limits))[1]
    assert "정답, A01: 답까지 가지 못했습니다(call_limit)." in problems
    assert "함정 답 1, A01: 답까지 가지 못했습니다(call_limit)." in problems


def test_runner_that_stops_early_is_caught(tool: SqlTool, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(selfcheck, "RESERVE_USD", 0)  # 상한을 0달러로 만들어 한 문항도 시작하지 못하게 한다
    problems = selfcheck.selfcheck(small_set(), tool)[1]
    assert problems[0].startswith("정답: 실행기가 멈췄습니다: 이 실행의 상한 0달러까지")


def test_question_missing_from_the_grades_is_caught(tool: SqlTool, monkeypatch: pytest.MonkeyPatch) -> None:
    whole = selfcheck.grade_all
    monkeypatch.setattr(selfcheck, "grade_all", lambda *args: whole(*args)[1:])
    assert "정답: 채점한 문항이 돌린 문항과 다릅니다." in selfcheck.selfcheck(small_set(), tool)[1]


def test_problems_name_the_question_by_its_number_only(tool: SqlTool, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(grade, "same_table", lambda *args: False)
    said = " ".join(selfcheck.selfcheck(changed("B01", rows=(("다른타운", 1.0),)), tool)[1])
    assert "B01" in said
    for secret in ("질문 글", "가온타운", "다른타운", "SELECT"):
        assert secret not in said


def test_prompt_and_graph_are_the_real_ones(tool: SqlTool, monkeypatch: pytest.MonkeyPatch) -> None:
    """모델만 가짜다. 실제 실행이 쓰는 Agent를 거친다."""
    built: list[str] = []

    class Watched(Agent):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            built.append(self.prompt.sha256)

    monkeypatch.setattr(selfcheck, "Agent", Watched)
    counts, _ = selfcheck.selfcheck(small_set(), tool)
    assert len(built) == len(counts)
