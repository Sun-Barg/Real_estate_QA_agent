"""사람이 검수할 Markdown을 만든다. 문항 파일과 DB에서 언제나 다시 만들 수 있고 손으로 고치지 않는다.

dev와 시험을 다른 파일로 쓴다. 프롬프트를 고치는 사람(과 모델)은 dev 파일만 연다. 시험 문항을 보고 프롬프트를
고치면 시험 점수가 실제보다 높게 나온다.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from itertools import groupby

from ..answer import STATUS_LABELS, Status
from ..report import KST, markdown_table
from ..sqltool import Cell, SqlTool
from . import SET_VERSION
from .build import run_sql
from .draft import RULE_MEANINGS
from .spec import Column, Kind, Question

SPLIT_LABELS = {"dev": "dev", "test": "시험"}


def shown(column: Column, value: Cell) -> str:
    """표에 보일 값. 실수는 질문이 정한 자릿수로 반올림하고 천 단위에 쉼표를 찍는다."""
    if value is None:
        # 정답의 빈 값은 거래가 없는 묶음의 평균 같은 값이다. 함정 SQL이 행을 하나도 고르지 못해도 최고가와 중앙값이
        # 비어 나온다.
        return "(빈 값)"
    if column.kind is Kind.REAL:
        unit = Decimal(1).scaleb(-(column.digits or 0))
        return f"{Decimal(str(value)).quantize(unit, ROUND_HALF_UP):,}"
    if column.kind is Kind.INT and column.name not in ("건축년도", "월"):
        return f"{value:,}"
    return str(value)


def short_answer(question: Question) -> str:
    """맨 위의 한눈에 보는 표에 적을 정답."""
    if question.status is not Status.ANSWERED:
        return STATUS_LABELS[question.status]
    graded = [
        " · ".join(
            shown(column, value)
            for column, value in zip(question.columns, row, strict=True)
            if column.kind is not Kind.LABEL
        )
        for row in question.rows
    ]
    return " / ".join(graded)


def answer_table(question: Question, wrong: Sequence[tuple[str, Sequence[Sequence[Cell]]]]) -> list[str]:
    """정답과 함정 SQL의 답을 나란히 놓은 표. 한 행짜리는 위아래로, 여러 행짜리는 옆으로 놓는다."""
    columns = question.columns
    gold = "정답" if question.status is Status.ANSWERED else "정답 SQL"
    tables = [(gold, question.rows), *((f"함정: {mistake}", rows) for mistake, rows in wrong)]
    if len(question.rows) == 1:
        # 행을 내지 않는 함정도 표에 남긴다. 빠지면 검수하는 사람이 그 함정이 있는지 모른다.
        nothing = ["(행 없음)", *[""] * (len(columns) - 1)]
        body = []
        for label, rows in tables:
            shown_rows = [[shown(c, v) for c, v in zip(columns, row, strict=True)] for row in rows]
            body += [[label, *line] for line in shown_rows or [nothing]]
        return markdown_table(["", *(column.name for column in columns)], body)
    header = [f"{column.name} ({label})" for label, _ in tables for column in columns]
    longest = max(len(rows) for _, rows in tables)
    body = []
    for number in range(longest):
        line: list[str] = []
        for _, rows in tables:
            row = rows[number] if number < len(rows) else None
            line += [""] * len(columns) if row is None else [shown(c, v) for c, v in zip(columns, row, strict=True)]
        body.append(line)
    return markdown_table(header, body)


def question_section(question: Question, tool: SqlTool) -> list[str]:
    lines = [f"### {question.id}. {question.aim}", "", f"**{question.question}**", ""]
    if question.status is not Status.ANSWERED:
        lines += [f"정답: **{STATUS_LABELS[question.status]}** (status만 채점한다)", ""]
    if question.sql is not None:
        wrong = [(trap.mistake, run_sql(tool, trap.sql).rows) for trap in question.traps]
        lines += [*answer_table(question, wrong), ""]
    if question.rules:
        lines += [f"질문에 적지 않은 규칙: {', '.join(question.rules)}", ""]
    if question.any_order:
        lines += ["질문이 행의 순서를 정해 주지 않는다. 채점은 행의 순서를 보지 않는다.", ""]
    if question.same_with_cancelled and question.status is Status.ANSWERED:
        lines += ["해제된 거래를 넣어도 답이 같다. 이 문항은 그 실수를 잡지 못한다.", ""]
    if question.sql is not None:
        lines += ["```sql", question.sql, "```", ""]
    return lines


def build_review(
    split: str, questions: Iterable[Question], tool: SqlTool, *, now: datetime, version: str = SET_VERSION
) -> str:
    questions = list(questions)
    label = SPLIT_LABELS[split]
    used = [rule for rule in RULE_MEANINGS if any(rule in q.rules for q in questions)]
    lines = [
        f"# 검수: {version} {label} {len(questions)}문항",
        "",
        (
            f"- 만든 때: {now.astimezone(KST):%Y-%m-%d %H:%M} (한국 시간). "
            "`python -m real_estate_qa_agent.questions review`가 "
            f"`questions/{version}/{split}.jsonl`과 DB에서 만들었다. 이 파일은 고치지 않는다."
        ),
        (
            "- 볼 것: 질문이 한 가지로 읽히는지, 정답 SQL이 질문과 같은 뜻인지, 정답이 그럴듯한지. 고칠 것은 문항 "
            "번호와 함께 스레드에 적는다. 질문 글은 말투만 고쳐도 된다."
        ),
        "- 표의 '함정'은 틀이 잡으려는 실수를 그대로 저지른 SQL의 답이다. 정답과 달라야 한다.",
        "- 실수는 질문이 정한 자릿수로 반올림해 보였다. 파일에는 반올림하지 않은 값이 있다.",
    ]
    if split == "test":
        lines.append("- 프롬프트나 도구 설명을 고치는 동안에는 이 파일을 열지 않는다. 그 일은 dev만 보고 한다.")
    lines += [
        "",
        "질문에 적지 않은 규칙(시스템 프롬프트에 맡긴 읽는 규칙과, 프롬프트가 정하지 않아 따로 정한 정답 규칙):",
        "",
    ]
    lines += [f"- {rule}: {RULE_MEANINGS[rule]}" for rule in used]
    lines += ["", "## 한눈에 보기", ""]
    lines += markdown_table(["번호", "질문", "정답"], [[q.id, q.question, short_answer(q)] for q in questions])
    lines.append("")
    for (letter, category), group in groupby(questions, key=lambda q: (q.id[0], q.category)):
        lines += [f"## {letter}. {category}", ""]
        for question in group:
            lines += question_section(question, tool)
    return "\n".join(lines).rstrip("\n") + "\n"
