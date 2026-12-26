"""문항의 모양과 문항 파일(JSONL).

파일의 한 줄이 문항 하나다. 정답(rows)은 정답 SQL의 결과를 반올림하지 않고 적는다. 반올림한 값을 적으면
PostgreSQL의 round()가 형에 따라 갈리는 곳(round(2.5)가 numeric이면 3, double precision이면 2)에서 맞은 답을
틀렸다고 할 수 있다. 몇 자리까지 견줄지는 열마다 digits에 적는다.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any

from ..answer import Status
from ..errors import QuestionSetError
from ..sqltool import Cell


class Kind(StrEnum):
    """정답 표의 열을 채점하는 방법(결정 7)."""

    INT = "int"  # 정확히 같아야 한다
    REAL = "real"  # 질문이 정한 자릿수의 반올림 범위 안이면 같다
    TEXT = "text"  # 앞뒤 공백을 정리한 뒤 완전히 같아야 한다
    LABEL = "label"  # 채점하지 않는다. 월별 표의 달, 요일별 표의 요일처럼 그 행이 무엇인지 적은 열이다


class RowOrder(StrEnum):
    """답의 행을 정답과 어떤 순서로 견주는지."""

    GIVEN = "given"  # 질문이 순서를 정해 준다. 행을 순서대로 견준다
    ANY = "any"  # 질문이 순서를 정해 줄 수 없다(말하면 어떻게 답하라는 것까지 알려 주게 된다). 순서를 보지 않는다


# 행의 순서를 보지 않는 문항의 정답이 가질 수 있는 가장 많은 행. 채점이 답의 행을 늘어놓는 순서를 모두 견주기 때문이다
# (8행이면 40,320가지).
MAX_ANY_ORDER_ROWS = 8


@dataclass(frozen=True)
class Column:
    name: str
    kind: Kind
    digits: int | None = None  # REAL만: 질문이 정한 소수 자릿수

    def __post_init__(self) -> None:
        if (self.kind is Kind.REAL) != (self.digits is not None):
            raise ValueError(f"자릿수는 REAL 열에만 적습니다: {self}")


@dataclass(frozen=True)
class Trap:
    """함정 SQL: 틀이 잡으려는 실수를 그대로 저지른 SQL. 그 답은 정답과 달라야 한다."""

    mistake: str
    sql: str


@dataclass(frozen=True)
class Question:
    id: str
    category: str
    aim: str  # 이 문항으로 보려는 것
    question: str
    status: Status
    sql: str | None  # 범위 밖 문항에는 없다
    columns: tuple[Column, ...]
    rows: tuple[tuple[Cell, ...], ...]
    rules: tuple[str, ...]  # 질문 글에 적지 않고 시스템 프롬프트에 맡긴 읽는 규칙
    traps: tuple[Trap, ...]
    # 해제된 거래를 넣어도 같은 답이 나오는지. 그러면 이 문항은 그 실수를 잡지 못한다. 뷰를 쓰지 않으면 None이다.
    same_with_cancelled: bool | None
    row_order: RowOrder = RowOrder.GIVEN

    def __post_init__(self) -> None:
        if self.row_order is RowOrder.ANY and len(self.rows) > MAX_ANY_ORDER_ROWS:
            raise ValueError(
                f"행의 순서를 보지 않는 문항의 정답은 {MAX_ANY_ORDER_ROWS}행 이하여야 합니다: "
                f"{self.id}, {len(self.rows)}행"
            )

    @property
    def any_order(self) -> bool:
        """채점이 행의 순서를 보지 않는 문항인지."""
        return self.row_order is RowOrder.ANY

    def to_json(self) -> str:
        columns = []
        for column in self.columns:
            entry: dict[str, Any] = {"name": column.name, "kind": column.kind.value}
            if column.digits is not None:
                entry["digits"] = column.digits
            columns.append(entry)
        record = {
            "id": self.id,
            "category": self.category,
            "aim": self.aim,
            "question": self.question,
            "status": self.status.value,
            "sql": self.sql,
            "columns": columns,
            "rows": [list(row) for row in self.rows],
            "rules": list(self.rules),
            "traps": [{"mistake": trap.mistake, "sql": trap.sql} for trap in self.traps],
            "same_with_cancelled": self.same_with_cancelled,
        }
        # 순서대로 견주는 문항에는 키를 적지 않는다. 이 키가 생기기 전에 굳힌 문항 파일(v0.2)이 그대로 다시 나온다.
        if self.row_order is not RowOrder.GIVEN:
            record["row_order"] = self.row_order.value
        return json.dumps(record, ensure_ascii=False, allow_nan=False)

    @classmethod
    def from_json(cls, line: str) -> Question:
        raw = json.loads(line)
        return cls(
            id=raw["id"],
            category=raw["category"],
            aim=raw["aim"],
            question=raw["question"],
            status=Status(raw["status"]),
            sql=raw["sql"],
            columns=tuple(Column(c["name"], Kind(c["kind"]), c.get("digits")) for c in raw["columns"]),
            rows=tuple(tuple(row) for row in raw["rows"]),
            rules=tuple(raw["rules"]),
            traps=tuple(Trap(t["mistake"], t["sql"]) for t in raw["traps"]),
            same_with_cancelled=raw["same_with_cancelled"],
            row_order=RowOrder(raw.get("row_order", RowOrder.GIVEN.value)),
        )


def dump_questions(path: Path, questions: Sequence[Question]) -> None:
    text = "".join(question.to_json() + "\n" for question in questions)
    path.write_text(text, encoding="utf-8", newline="\n")


def load_questions(path: Path) -> list[Question]:
    if not path.is_file():
        raise QuestionSetError(f"문항 파일이 없습니다: {path.as_posix()}. 저장소 폴더에서 실행했는지 확인하세요.")
    questions = []
    # splitlines()는 U+2028 같은 글자에서도 나눈다. JSON은 그런 글자를 그대로 적으므로 줄바꿈으로만 나눈다.
    lines = path.read_text(encoding="utf-8").removesuffix("\n").split("\n")
    for number, line in enumerate(lines, start=1):
        try:
            questions.append(Question.from_json(line))
        except (ValueError, KeyError, TypeError) as exc:
            raise QuestionSetError(f"{path.as_posix()}의 {number}번째 줄을 읽지 못했습니다: {exc!r}") from None
    return questions
