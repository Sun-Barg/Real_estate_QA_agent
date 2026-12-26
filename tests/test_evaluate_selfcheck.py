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
from fake_set import COUNT, MEAN, MONTH, NAME, WHOLE, make_question, small_set

from real_estate_qa_agent.evaluate import grade, selfcheck
from real_estate_qa_agent.evaluate.grade import Grounding
from real_estate_qa_agent.evaluate.selfcheck import make_trials
from real_estate_qa_agent.graph import Agent
from real_estate_qa_agent.questions.check import question_problems
from real_estate_qa_agent.questions.compare import same_value
from real_estate_qa_agent.questions.spec import Kind, Question, RowOrder, Trap
from real_estate_qa_agent.questions.sql import ALL, LIVE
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


@pytest.mark.parametrize(
    ("columns", "rows", "constant"),
    [
        ((COUNT,), ((1,),), 2),  # 정답이 1뿐인 문항. 1로 채우면 정답과 같아진다
        ((COUNT,), ((0,),), 1),
        ((COUNT, COUNT), ((1, 2), (2, 3)), 4),  # 한 열이라도 같아질 수 있는 수는 쓰지 않는다
        ((MONTH, COUNT), ((1, 30), (2, 45)), 1),  # 채점하지 않는 열의 값은 피하지 않는다
        ((WHOLE,), ((0.5,),), 2),  # 정수로 물은 0.5에는 1을 적어도 맞다
        ((WHOLE,), ((1.5,),), 3),  # 정수로 물은 1.5에는 1을 적어도 2를 적어도 맞다
        ((WHOLE,), ((1.6,),), 1),
        ((MEAN,), ((1.04,),), 2),  # 소수 첫째 자리로 물은 1.04에는 1을 적어도 맞다
        ((MEAN,), ((1.06,),), 1),
        ((NAME, COUNT), (("1", 2),), 3),  # 글자 열에 숫자 1을 적으면 '1'과 같다
        ((COUNT, MEAN), ((1, None), (0, None)), 2),  # 빈 값은 어느 숫자와도 같지 않다
    ],
)
def test_constant_is_never_a_right_value(columns: tuple, rows: tuple, constant: int) -> None:
    """v0.3 채점 규칙 3."""
    question = make_question("A01", columns, rows)
    table = next(trial for trial in make_trials([question]) if trial.name == "상수 답").scripts["A01"].table([])
    assert table == [[constant] * len(columns) for _ in rows]
    graded = [(column, gold) for row in rows for column, gold in zip(columns, row, strict=True)]
    assert not any(same_value(column, gold, constant) for column, gold in graded if column.kind is not Kind.LABEL)


def values(*rows: tuple, names: tuple[str, ...]) -> str:
    """값을 바로 적은 정답 SQL."""
    cells = ", ".join("(" + ", ".join("NULL" if v is None else repr(v) for v in row) + ")" for row in rows)
    return f"SELECT * FROM (VALUES {cells}) AS t({', '.join(chr(34) + name + chr(34) for name in names)})"


SHAPES = [
    make_question("A01", rows=((1,),), sql='SELECT 1 AS "거래 건수"'),  # 정답이 1뿐
    make_question("A02", (COUNT, MEAN), ((0, 0.0),), sql='SELECT 0 AS "거래 건수", 0.0 AS "평균"'),  # 0뿐
    make_question(  # 거래가 없는 달: 건수는 0이고 평균은 빈 값
        "D01",
        (MONTH, COUNT, MEAN),
        ((1, 3, 84.25), (2, 0, None), (3, 1, 1.0)),
        sql=values((1, 3, 84.25), (2, 0, None), (3, 1, 1.0), names=("월", "거래 건수", "평균")),
        traps=(("빈 값을 0으로", values((1, 3, 84.25), (2, 0, 0), (3, 1, 1.0), names=("a", "b", "c"))),),
    ),
    make_question(  # 도구의 행 수 제한만큼 긴 표
        "B01",
        (COUNT,),
        tuple((n,) for n in range(1, 51)),
        sql='SELECT n AS "거래 건수" FROM generate_series(1, 50) AS n ORDER BY n',
    ),
    replace(  # 행의 순서를 보지 않는 문항. 순서만 바꾼 것은 틀린 답이 아니므로 값을 바꾼 함정을 둔다
        make_question(
            "G01",
            (NAME, COUNT),
            (("가온구", 12), ("나래구", 7)),
            sql=values(("가온구", 12), ("나래구", 7), names=("구", "거래 건수")),
            traps=(("건수가 다른 구에 붙음", values(("나래구", 12), ("가온구", 7), names=("a", "b"))),),
        ),
        row_order=RowOrder.ANY,
    ),
]


def test_shapes_of_the_new_questions_pass(tool: SqlTool) -> None:
    """v0.3의 문항에 나오는 정답의 모양: 1뿐, 0뿐, 빈 값이 섞인 표, 50행, 행의 순서를 보지 않는 문항."""
    counts, problems = selfcheck.selfcheck(SHAPES, tool)
    assert problems == []
    assert counts == {"정답": 5, "빈 답": 5, "상수 답": 5, "함정 답 1": 2}


def test_rows_out_of_order_are_wrong_unless_the_question_says_so(tool: SqlTool) -> None:
    """순서만 바꾼 함정은 순서대로 견주는 문항에서는 틀린 답이고, 순서를 보지 않는 문항에서는 정답과 같아 걸린다."""
    swapped = Trap("순서만 바꿈", values(("나래구", 7), ("가온구", 12), names=("a", "b")))
    free = replace(SHAPES[-1], traps=(swapped,))
    assert selfcheck.selfcheck([free], tool)[1] == ["함정 답 1, G01: 맞았다고 채점했습니다."]
    assert selfcheck.selfcheck([replace(free, row_order=RowOrder.GIVEN)], tool)[1] == []


def test_check_of_the_question_file_follows_the_row_order_of_the_question(tool: SqlTool) -> None:
    """실행 전에 문항 파일과 DB를 견주는 확인(questions/check.py)도 채점과 같은 눈으로 본다.

    행의 순서만 바꾼 답은 순서를 보지 않는 문항에서는 정답과 같은 답이다. 그런 함정 SQL은 함정이 아니라고 알리고,
    해제된 거래를 넣었을 때 순서만 달라지는 문항은 '같은 답이 나온다'로 적혀 있어야 한다.
    """
    names, rows = ("단지명", "거래 건수"), (("나래구", 7), ("가온구", 12))
    # 표 이름을 바꿔 넣으면 정렬의 방향이 뒤집히는 SQL. 해제된 거래를 넣으면 행의 순서만 달라지는 경우를 지어낸 것이다.
    turns = f"{values(*rows, names=names)} ORDER BY CASE WHEN '{LIVE}' = '{ALL}' THEN -1 ELSE 1 END * \"거래 건수\""
    swapped = Trap("순서만 바꿈", values(*reversed(rows), names=names))
    free = replace(make_question("G01", (NAME, COUNT), rows, sql=turns), traps=(swapped,), row_order=RowOrder.ANY)
    strict = replace(free, row_order=RowOrder.GIVEN)
    assert question_problems(tool, replace(strict, same_with_cancelled=False)) == []
    assert question_problems(tool, replace(free, same_with_cancelled=True)) == [
        "G01: 1번째 함정 SQL의 답이 정답과 같습니다."
    ]
    assert question_problems(tool, replace(free, traps=(), same_with_cancelled=True)) == []
    for question in (replace(free, same_with_cancelled=False), replace(strict, same_with_cancelled=True)):
        assert question_problems(tool, replace(question, traps=())) == [
            "G01: 해제된 거래를 넣었을 때 같은 답이 나오는지가 파일과 다릅니다."
        ]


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
        # 정답 표가 비어 있으면 맞은 답을 가릴 수 없다. 그런 문항은 '정답'에서 걸린다.
        ([make_question("A01", rows=(), sql="SELECT 1 AS n WHERE false")], "정답, A01: 틀렸다고 채점했습니다."),
    ],
)
def test_bad_question_is_named(tool: SqlTool, questions: list[Question], problem: str) -> None:
    assert problem in selfcheck.selfcheck(questions, tool)[1]


def test_grader_that_accepts_anything_is_caught(tool: SqlTool, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(grade, "same_table", lambda *args, **kwargs: True)
    problems = selfcheck.selfcheck(small_set(), tool)[1]
    assert sum("맞았다고" in problem for problem in problems) == 13  # 앞 다섯 범주 넷의 빈 답, 상수 답, 함정 답 다섯
    assert not any("정답, " in problem for problem in problems)


def test_grader_that_accepts_nothing_is_caught(tool: SqlTool, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(grade, "same_table", lambda *args, **kwargs: False)
    problems = selfcheck.selfcheck(small_set(), tool)[1]
    assert problems == [f"정답, {i}: 틀렸다고 채점했습니다." for i in ("A01", "A02", "B01", "D01")]


@pytest.mark.parametrize(("always", "caught"), [(Grounding.EXACT, 12), (Grounding.MISMATCH, 10)])
def test_grounding_that_never_changes_is_caught(
    tool: SqlTool, monkeypatch: pytest.MonkeyPatch, always: Grounding, caught: int
) -> None:
    """언제나 일치라고 하면 빈 답과 상수 답 12개에서, 언제나 다르다고 하면 정답 넷과 함정 답 여섯에서 걸린다."""
    monkeypatch.setattr(grade, "grounding", lambda *args, **kwargs: always)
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
    monkeypatch.setattr(grade, "same_table", lambda *args, **kwargs: False)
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
