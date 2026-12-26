"""정답 표와 답의 표를 견준다(v0.2 결정 7의 표 비교 규칙, v0.3에서 정한 채점 규칙 1, 2, 6).

- 정답 표의 열마다, 모든 행의 값이 같은 열이 답의 표에 있으면 맞다. 열 이름, 열 순서, 남는 열은 보지 않는다.
- 짝은 일대일이다. 답의 열 하나는 정답의 열 하나와만 짝짓는다(v0.3 채점 규칙 1). 값이 같은 두 열을 묻는 문항에 한
  열만 적은 답은 틀린 답이다.
- 정수는 정확히 같아야 한다. 실수는 답과 정답의 차이가 질문이 정한 자릿수의 마지막 자리 반 단위(소수 첫째 자리면
  0.05)를 넘지 않으면 같다. 답을 반올림해서 견주지 않는다. 그래서 정답이 반올림의 경계에 정확히 걸리면 올린 값과
  내린 값을 모두 받는다(v0.3 채점 규칙 6). 글자는 앞뒤 공백을 정리한 뒤 완전히 같아야 한다.
- 정답의 빈 값은 답의 null과만 같고, 답의 null은 정답의 빈 값과만 같다(v0.3 채점 규칙 2).
- 행은 순서대로 견준다. 여러 행이 나오는 문항은 질문이 순서를 정해 준다. 질문이 순서를 정해 줄 수 없는 문항
  (spec.RowOrder.ANY)만 행의 순서를 보지 않는다.

문항을 만들 때는 함정 SQL의 답이 정답과 같은지를, 채점할 때는 모델의 답이 정답과 같은지를 이 함수로 가린다
(evaluate/grade.py).
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from decimal import Decimal
from itertools import permutations

from ..sqltool import Cell
from .spec import MAX_ANY_ORDER_ROWS, Column, Kind

# 정답의 값 하나와 답의 값 하나가 같은지를 가리는 함수의 모양. 채점은 same_value를 쓴다.
Same = Callable[[Column, Cell, Cell], bool]


def same_value(column: Column, gold: Cell, value: Cell) -> bool:
    """정답의 값 하나와 답의 값 하나가 같은지."""
    if gold is None or value is None:
        return gold is None and value is None
    if isinstance(value, bool):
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


def _pairs(fits: Sequence[frozenset[int]]) -> tuple[int | None, ...]:
    """정답 열마다 답의 열 하나씩, 같은 답의 열을 두 번 쓰지 않고 짝짓는다.

    fits[i]는 i번째 정답 열과 맞는 답의 열들이다.
    짝지은 열이 가장 많은 짝짓기를 고르고, 그런 것이 여럿이면 앞의 정답 열부터 가장 앞의 답 열을 쓰는 것을 고른다.
    앞에서부터 맞는 열을 그냥 집으면, 뒤의 정답 열이 짝지을 수 있는 하나뿐인 답의 열을 앞의 정답 열이 먼저 가져가서
    있는 짝을 놓칠 수 있다.
    """

    def most(start: int, used: frozenset[int]) -> int:
        """start번째부터의 정답 열을, used에 없는 답의 열과 가장 많이 짝지은 수(이분 매칭의 증가 경로)."""
        owner: dict[int, int] = {}

        def claim(i: int, seen: set[int]) -> bool:
            for j in sorted(fits[i] - used):
                if j in seen:
                    continue
                seen.add(j)
                if j not in owner or claim(owner[j], seen):
                    owner[j] = i
                    return True
            return False

        return sum(claim(i, set()) for i in range(start, len(fits)))

    chosen: list[int | None] = []
    used: frozenset[int] = frozenset()
    for i in range(len(fits)):
        best = most(i, used)
        # i번째 정답 열을 j와 짝지어도 남은 열로 지을 수 있는 짝의 수가 줄지 않는 가장 앞의 j. 없으면 비워 둔다.
        pick = next((j for j in sorted(fits[i] - used) if 1 + most(i + 1, used | {j}) == best), None)
        chosen.append(pick)
        if pick is not None:
            used |= {pick}
    return tuple(chosen)


def _in_order(
    columns: Sequence[Column], gold: Sequence[Sequence[Cell]], rows: Sequence[Sequence[Cell]], same: Same
) -> tuple[int | None, ...]:
    """행을 적힌 순서대로 견줘, 채점하는 정답 열마다 짝지은 답의 열(1부터). 행의 수는 같아야 한다."""
    width = min((len(row) for row in rows), default=0)
    graded = [index for index, column in enumerate(columns) if column.kind is not Kind.LABEL]
    fits = [
        frozenset(
            j
            for j in range(width)
            if all(same(columns[index], want[index], got[j]) for want, got in zip(gold, rows, strict=True))
        )
        for index in graded
    ]
    return tuple(None if place is None else place + 1 for place in _pairs(fits))


def matched_columns(
    columns: Sequence[Column],
    gold: Sequence[Sequence[Cell]],
    rows: Sequence[Sequence[Cell]],
    *,
    any_order: bool = False,
    same: Same = same_value,
) -> tuple[int | None, ...]:
    """채점하는 정답 열마다, 모든 행의 값이 같아 짝지은 답의 열이 몇 번째인지(1부터). 짝이 없으면 None이다.

    any_order면 답의 행을 늘어놓는 순서 가운데 모든 열이 짝지어지는 것을 찾아 그 짝을 준다. 그런 순서가 없으면 적힌
    순서대로 견준 짝을 준다. 순서를 모두 견주므로 정답은 MAX_ANY_ORDER_ROWS행 이하여야 한다.
    """
    graded = sum(column.kind is not Kind.LABEL for column in columns)
    if len(rows) != len(gold):
        return (None,) * graded
    if any_order:
        if len(gold) > MAX_ANY_ORDER_ROWS:
            raise ValueError(f"행의 순서를 보지 않는 비교는 {MAX_ANY_ORDER_ROWS}행까지만 합니다: {len(gold)}행")
        for arranged in permutations(rows):
            found = _in_order(columns, gold, arranged, same)
            if None not in found:
                return found
    return _in_order(columns, gold, rows, same)


def same_table(
    columns: Sequence[Column],
    gold: Sequence[Sequence[Cell]],
    rows: Sequence[Sequence[Cell]],
    *,
    any_order: bool = False,
    same: Same = same_value,
) -> bool:
    """답의 표(rows)가 정답 표(gold)와 맞는지."""
    return len(rows) == len(gold) and None not in matched_columns(columns, gold, rows, any_order=any_order, same=same)
