"""파일에 적힌 정답이 지금 DB에서도 나오는지 본다.

채점의 기준은 유료 실행을 하는 PC의 DB와 맞아야 한다. 정답은 클라우드의 시험용 DB에서 만들었으므로 PC에서 이
확인을 한 번 돌리고, 실행기도 모델을 부르기 전에 같은 함수를 부른다. 하나라도 다르면 멈춘다.
"""

from __future__ import annotations

from collections.abc import Iterable

from ..sqltool import SqlTool
from .build import run_sql
from .compare import same_table
from .spec import Question
from .sql import ALL, LIVE


def question_problems(tool: SqlTool, question: Question) -> list[str]:
    """문항 하나에서 파일과 DB가 다른 점. 같으면 빈 목록."""
    if question.sql is None:
        return []
    result = run_sql(tool, question.sql)
    names = tuple(column.name for column in question.columns)
    if (result.columns, result.rows) != (names, question.rows):
        return [f"{question.id}: 파일의 정답 {list(question.rows)}이(가) DB에서는 {list(result.rows)}입니다."]
    problems = [
        f"{question.id}: 함정 SQL의 답이 정답과 같습니다({trap.mistake})."
        for trap in question.traps
        if same_table(question.columns, question.rows, run_sql(tool, trap.sql).rows)
    ]
    if question.same_with_cancelled is not None:
        with_cancelled = run_sql(tool, question.sql.replace(LIVE, ALL)).rows
        if same_table(question.columns, question.rows, with_cancelled) != question.same_with_cancelled:
            problems.append(f"{question.id}: 해제된 거래를 넣었을 때 같은 답이 나오는지가 파일과 다릅니다.")
    return problems


def set_problems(tool: SqlTool, questions: Iterable[Question]) -> list[str]:
    return [problem for question in questions for problem in question_problems(tool, question)]
