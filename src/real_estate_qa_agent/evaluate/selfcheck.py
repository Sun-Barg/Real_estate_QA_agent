"""가짜 답 시험: 답을 미리 정해 둔 가짜 모델로 실행기와 채점기를 끝까지 돌려 본다(결정 7).

    정답        정답 SQL을 돌려 그 결과를 질문이 정한 자릿수로 적는다      모두 맞아야 하고 근거가 일치해야 한다
    빈 답       SQL 없이 빈 표를 낸다                                      모두 틀려야 하고 근거가 없어야 한다
    상수 답     SQL 없이, 정답과 같은 크기의 표를 한 숫자로 채워 낸다      모두 틀려야 하고 근거가 없어야 한다
    함정 답     함정 SQL을 돌려 그 결과를 적는다                           모두 틀려야 하고 근거는 일치해야 한다

채점기가 맞은 답을 틀렸다고 하거나 틀린 답을 맞았다고 하면 유료 실행의 숫자가 뜻을 잃는다. 그래서 evaluate run은 모델을
부르기 전에 이번에 돌릴 문항으로 이 시험을 하고, 하나라도 어긋나면 시작하지 않는다. 모델만 가짜이고 그래프, SQL 도구,
기록 파일, 채점기는 실제 실행이 쓰는 것이다. 기록은 임시 폴더에 쓰고 지운다. 요금이 나오지 않는다.

상수 답을 채우는 숫자는 1이고, 1이 정답의 어느 값과 같다고 채점될 수 있으면 그렇지 않은 가장 작은 자연수다(v0.3 채점
규칙 3). 언제나 1로 채우면 정답이 1뿐인 문항에서 상수 답이 정답과 같아져 이 시험이 멈춘다.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from langchain_core.messages import AIMessage, AnyMessage, ToolMessage

from ..answer import Status
from ..graph import Agent, Outcome
from ..meter import Meter
from ..model import DEFAULT_MODEL
from ..questions.spec import Column, Kind, Question
from ..records import RECORDS_FILE, RESERVE_USD, read_records
from ..sqltool import TOOL_NAME, Cell, SqlTool
from .grade import Grounding
from .runner import Budget, Runner, make_jobs
from .summary import grade_all


@dataclass(frozen=True)
class Script:
    """가짜 모델이 문항 하나에 할 일."""

    status: Status
    sql: str | None = None  # 있으면 먼저 돌리고 답에도 적는다
    # SQL의 결과를 답의 표로 옮긴다. SQL이 없으면 빈 결과를 받는다.
    table: Callable[[Sequence[Sequence[Cell]]], list[list[Cell]]] = lambda rows: []


@dataclass(frozen=True)
class Trial:
    """가짜 답 한 벌과, 채점기가 내야 하는 판정."""

    name: str
    scripts: Mapping[str, Script]  # 문항 번호마다. 없는 문항은 돌리지 않는다
    correct: bool
    grounded: bool


def _written(column: Column, value: Cell) -> Cell:
    """답에 적을 값: 실수는 질문이 정한 자릿수로 반올림한다. 소수가 없으면 정수로 적는다.

    41830.27을 41830.0으로 적으면 '소수 첫째 자리까지 적은 값'이 되어, 채점기가 근거와 다르다고 본다.
    """
    if column.kind is not Kind.REAL or value is None:
        return value
    rounded = Decimal(str(value)).quantize(Decimal(1).scaleb(-column.digits), ROUND_HALF_UP)
    return float(rounded) if column.digits else int(rounded)


def _copy(question: Question) -> Callable[[Sequence[Sequence[Cell]]], list[list[Cell]]]:
    """SQL의 결과를 답의 표로 옮겨 적는 함수."""
    return lambda rows: [[_written(c, v) for c, v in zip(question.columns, row, strict=True)] for row in rows]


def _apart(question: Question) -> int:
    """정답 표에서 채점하는 어느 칸과도 같다고 채점될 수 없는 가장 작은 자연수.

    채점기의 비교 함수를 부르지 않고 규칙을 여기에 다시 적었다. 채점기가 틀렸을 때 이 시험까지 함께 틀리지 않게 하려는
    것이다. 정수 칸은 같은 수, 실수 칸은 차이가 질문이 정한 자릿수의 반 단위 이하인 수, 글자 칸은 적으면 같은 글자가
    되는 수를 피한다.
    """
    numbers: list[tuple[Decimal, Decimal]] = []  # (정답의 값, 같다고 보는 차이의 한계)
    texts: set[str] = set()
    for row in question.rows:
        for column, value in zip(question.columns, row, strict=True):
            if column.kind is Kind.LABEL or value is None or isinstance(value, bool):
                continue
            if column.kind is Kind.TEXT:
                texts.add(str(value).strip())
            else:
                allowed = Decimal(0) if column.digits is None else Decimal(5).scaleb(-column.digits - 1)
                numbers.append((Decimal(str(value)), allowed))
    constant = 1
    while str(constant) in texts or any(abs(constant - gold) <= allowed for gold, allowed in numbers):
        constant += 1
    return constant


def _constant(question: Question) -> Callable[[Sequence[Sequence[Cell]]], list[list[Cell]]]:
    """정답과 같은 크기의 표를 한 숫자로 채우는 함수. 정답 표가 없는 문항에는 한 칸짜리를 낸다."""
    width, height, constant = max(1, len(question.columns)), max(1, len(question.rows)), _apart(question)
    return lambda rows: [[constant] * width for _ in range(height)]


def make_trials(questions: Sequence[Question]) -> list[Trial]:
    right = {
        q.id: Script(q.status, q.sql, _copy(q)) if q.status is Status.ANSWERED else Script(q.status, q.sql)
        for q in questions
    }
    trials = [
        Trial("정답", right, correct=True, grounded=True),
        Trial("빈 답", {q.id: Script(Status.ANSWERED) for q in questions}, correct=False, grounded=False),
        Trial(
            "상수 답",
            {q.id: Script(Status.ANSWERED, table=_constant(q)) for q in questions},
            correct=False,
            grounded=False,
        ),
    ]
    for number in range(max((len(q.traps) for q in questions), default=0)):
        scripts = {
            q.id: Script(Status.ANSWERED, q.traps[number].sql, _copy(q)) for q in questions if number < len(q.traps)
        }
        trials.append(Trial(f"함정 답 {number + 1}", scripts, correct=False, grounded=True))
    return trials


class ScriptModel:
    """Script대로 답하는 가짜 모델. 문항은 질문 글로 알아본다."""

    def __init__(self, scripts: Mapping[str, Script]) -> None:
        self._scripts = scripts  # 질문 글마다

    def invoke(self, messages: Sequence[AnyMessage], /) -> AIMessage:
        script, last = self._scripts[messages[1].content], messages[-1]  # messages[0]은 시스템 프롬프트다
        ran = isinstance(last, ToolMessage)
        if script.sql is not None and not ran:
            call = {"name": TOOL_NAME, "args": {"query": script.sql}, "id": "toolu_selfcheck", "type": "tool_call"}
            return self._reply("tool_use", [], [call])
        table = script.table(json.loads(last.content).get("rows", []) if ran else [])
        answer = {
            "status": script.status.value,
            "sql": script.sql,
            "columns": [f"열 {number}" for number in range(1, len(table[0]) + 1)] if table else [],
            "rows": table,
            "answer_text": "가짜 답",
        }
        return self._reply("end_turn", [{"type": "text", "text": json.dumps(answer, ensure_ascii=False)}], [])

    @staticmethod
    def _reply(stop_reason: str, content: list[Any], tool_calls: list[Any]) -> AIMessage:
        usage = {"input_tokens": 0, "output_tokens": 0}
        told = {"stop_reason": stop_reason, "model": DEFAULT_MODEL, "usage": usage}
        return AIMessage(content=content, tool_calls=tool_calls, response_metadata=told)


def _trial_problems(trial: Trial, questions: Sequence[Question], tool: SqlTool, root: Path) -> list[str]:
    asked = [question for question in questions if question.id in trial.scripts]
    jobs = make_jobs(asked, repeats=1)
    meter = Meter(ScriptModel({question.question: trial.scripts[question.id] for question in asked}), DEFAULT_MODEL)
    budget = Budget(root=root, folder=root / trial.name, run_limit=RESERVE_USD)
    stopped = Runner(Agent(meter, tool), meter, jobs, budget, level=logging.DEBUG).run()
    if stopped:
        return [f"{trial.name}: 실행기가 멈췄습니다: {stopped}"]
    graded = grade_all(jobs, read_records(budget.folder / RECORDS_FILE), tool.run)
    problems = []
    if [item.question.id for item in graded] != [question.id for question in asked]:
        problems.append(f"{trial.name}: 채점한 문항이 돌린 문항과 다릅니다.")
    for item in graded:
        where, found = f"{trial.name}, {item.question.id}", item.grade.grounding
        if item.record["outcome"] != Outcome.ANSWER.value:
            problems.append(f"{where}: 답까지 가지 못했습니다({item.record['outcome']}).")
        elif item.grade.correct is not trial.correct:
            problems.append(f"{where}: {'맞았다' if item.grade.correct else '틀렸다'}고 채점했습니다.")
        elif found is not None and (found is not Grounding.MISMATCH) is not trial.grounded:
            problems.append(f"{where}: 근거를 '{found.value}'로 봤습니다.")
    return problems


def selfcheck(questions: Sequence[Question], tool: SqlTool) -> tuple[dict[str, int], list[str]]:
    """({가짜 답의 이름: 돌린 문항 수}, 어긋난 것의 목록). 목록이 비어 있어야 한다. 문항은 번호로만 적는다."""
    trials = make_trials(questions)
    problems: list[str] = []
    with TemporaryDirectory(prefix="reqa_selfcheck_") as folder:
        for trial in trials:
            problems += _trial_problems(trial, questions, tool, Path(folder))
    return {trial.name: len(trial.scripts) for trial in trials}, problems
