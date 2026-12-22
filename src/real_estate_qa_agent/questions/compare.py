"""정답 표와 답의 표를 견준다(결정 7의 표 비교 규칙).

- 정답 표의 열마다, 모든 행의 값이 같은 열이 답의 표에 있으면 맞다. 열 이름, 열 순서, 남는 열은 보지 않는다.
- 정수는 정확히 같아야 한다. 실수는 질문이 정한 자릿수의 반올림 범위 안이면 같다. 글자는 앞뒤 공백을 정리한 뒤
  완전히 같아야 한다.
- 행은 순서대로 견준다. 여러 행이 나오는 문항은 모두 질문이 순서를 정해 준다.

여기서는 함정 SQL의 답이 정답과 같은지를 가리는 데 쓴다. 채점기도 같은 함수를 쓴다.
"""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal

from ..sqltool import Cell
from .spec import Column, Kind


def same_value(column: Column, gold: Cell, value: Cell) -> bool:
    """정답의 값 하나와 답의 값 하나가 같은지."""
    if value is None or isinstance(value, bool):
        return False
    if column.kind is Kind.TEXT:
        # 여섯 자리 계약월처럼 숫자로만 된 글자는 답이 숫자로 적었어도 같은 값으로 본다(202111과 '202111').
        return str(value).strip() == str(gold).strip()
    if isinstance(value, str):
        return False
    # float끼리 빼면 12.3 - 12.25가 0.05를 넘는다. 적힌 글자 그대로의 십진수로 뺀다.
    difference = abs(Decimal(str(value)) - Decimal(str(gold)))
    allowed = Decimal(0) if column.digits is None else Decimal(5).scaleb(-column.digits - 1)
    return difference <= allowed


def same_table(columns: Sequence[Column], gold: Sequence[Sequence[Cell]], rows: Sequence[Sequence[Cell]]) -> bool:
    """답의 표(rows)가 정답 표(gold)와 맞는지."""
    if len(rows) != len(gold):
        return False
    width = min((len(row) for row in rows), default=0)

    def found(index: int, column: Column) -> bool:
        return any(
            all(same_value(column, want[index], got[j]) for want, got in zip(gold, rows, strict=True))
            for j in range(width)
        )

    return all(found(i, column) for i, column in enumerate(columns) if column.kind is not Kind.LABEL)
