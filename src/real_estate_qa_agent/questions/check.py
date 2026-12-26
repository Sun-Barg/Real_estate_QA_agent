"""파일에 적힌 정답이 지금 DB에서도 나오는지 본다.

채점의 기준은 유료 실행을 하는 PC의 DB와 맞아야 한다. 정답은 클라우드의 시험용 DB에서 만들었으므로 PC에서 이
확인을 한 번 돌리고, 실행기와 채점기도 일을 시작하기 전에 같은 함수를 부른다. 하나라도 다르면 멈춘다.

알리는 글에는 문항 번호와 무엇이 어긋났는지만 적는다. 화면에 찍히는 글이라, 여기에 정답이나 SQL이 들어가면 프롬프트를
고치는 사람(과 모델)이 시험 문항을 보게 된다. 값은 questions review가 쓰는 파일에서 본다.
"""

from __future__ import annotations

from collections.abc import Iterable

from ..errors import QuestionSetError
from ..sqltool import SqlTool
from .build import run_sql
from .compare import same_table
from .spec import Question
from .sql import ALL, LIVE


def question_problems(tool: SqlTool, question: Question) -> list[str]:
    """문항 하나에서 파일과 DB가 다른 점. 같으면 빈 목록."""
    if question.sql is None:
        return []
    try:
        result = run_sql(tool, question.sql)
        names = tuple(column.name for column in question.columns)
        if (result.columns, result.rows) != (names, question.rows):
            return [f"{question.id}: 정답 SQL의 결과가 파일의 정답과 다릅니다."]
        problems = [
            f"{question.id}: {number}번째 함정 SQL의 답이 정답과 같습니다."
            for number, trap in enumerate(question.traps, start=1)
            if same_table(question.columns, question.rows, run_sql(tool, trap.sql).rows, any_order=question.any_order)
        ]
        if question.same_with_cancelled is not None:
            with_cancelled = run_sql(tool, question.sql.replace(LIVE, ALL)).rows
            same = same_table(question.columns, question.rows, with_cancelled, any_order=question.any_order)
            if same != question.same_with_cancelled:
                problems.append(f"{question.id}: 해제된 거래를 넣었을 때 같은 답이 나오는지가 파일과 다릅니다.")
    except QuestionSetError:  # 이 오류의 글에는 SQL이 들어 있다
        return [f"{question.id}: SQL이 오류를 냈거나 결과가 도구의 행 수 제한을 넘었습니다."]
    return problems


def set_problems(tool: SqlTool, questions: Iterable[Question]) -> list[str]:
    return [problem for question in questions for problem in question_problems(tool, question)]
