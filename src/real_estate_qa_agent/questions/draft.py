"""틀과, 틀에 값을 넣은 문항 초안."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from ..answer import Status
from .draw import Draw
from .spec import Kind, Trap
from .sql import ALL, LIVE

CATEGORIES = {
    "A": "단순 집계",
    "B": "조건 조합",
    "C": "순위와 비교",
    "D": "시계열",
    "E": "해제와 등기",
    "F": "답하면 안 되거나 자료가 없는 질문",
}

# 질문 글에 적지 않고 시스템 프롬프트에 맡긴 읽는 규칙. 검수 파일이 이름과 뜻을 함께 보인다.
LIVE_ONLY = "해제 제외"
WHOLE_AREA = "전용 정수 면적"
PYEONG = "평 환산"
FIND_APT = "단지 찾기"
ZERO_IS_ANSWER = "0건은 답함"
RULE_MEANINGS = {
    LIVE_ONLY: "해제된 거래를 뺀다. 질문이 해제를 묻지 않으면 뷰 apt_trade_not_cancelled로 답한다.",
    WHOLE_AREA: "'전용 84㎡'는 84 이상 85 미만으로 읽는다.",
    PYEONG: "'평'은 전용면적을 3.3058로 나눈 값으로 읽는다.",
    FIND_APT: "단지는 이름으로 찾은 뒤 단지 번호(apt_seq)로 고른다.",
    ZERO_IS_ANSWER: "건수를 물었는데 맞는 거래가 없으면 '해당 거래 없음'이 아니라 0으로 답한다.",
}

# 정답 표의 열 하나를 채점하는 방법과 자릿수. 열 이름은 정답 SQL의 별칭에서 온다.
ColumnRule = tuple[Kind, int | None]
INT: ColumnRule = (Kind.INT, None)
TEXT: ColumnRule = (Kind.TEXT, None)
LABEL: ColumnRule = (Kind.LABEL, None)


def real(digits: int) -> ColumnRule:
    return Kind.REAL, digits


@dataclass
class Draft:
    """틀에 값을 넣은 문항 하나. 정답이 아직 없고 버리는 규칙(build.settle)을 지나지 않았다."""

    question: str
    sql: str | None = None
    columns: tuple[ColumnRule, ...] = ()
    row_count: int = 1
    status: Status = Status.ANSWERED
    rules: tuple[str, ...] = ()
    traps: list[Trap] = field(default_factory=list)

    # 아래 넷은 버리는 규칙에만 쓰고 문항 파일에는 남기지 않는다.
    # 평균, 중앙값, 비율이 거래 몇 건에서 나왔는지 세는 SQL. 여러 행이면 가장 적은 행의 수다. 비율이면 분모를 센다.
    base: str | None = None
    min_base: int = 10
    # 순위 문항에서 정답보다 한 줄 더 뽑는 SQL. 정답의 마지막 열이 순위를 정한 값이다.
    ranking: str | None = None
    # (뜻, 0이 아니어야 하는 수를 세는 SQL)
    needs: tuple[tuple[str, str], ...] = ()

    def trap(self, mistake: str, right: str, wrong: str) -> Draft:
        """정답 SQL의 right를 wrong으로 바꾼 함정 SQL을 더한다."""
        if self.sql is None or right not in self.sql:
            raise ValueError(f"함정을 만들 곳이 정답 SQL에 없습니다({mistake}): {right}")
        return self.trap_sql(mistake, self.sql.replace(right, wrong))

    def trap_sql(self, mistake: str, sql: str) -> Draft:
        self.traps.append(Trap(mistake, sql))
        return self

    def trap_cancelled(self) -> Draft:
        return self.trap("해제된 거래를 넣음", LIVE, ALL)

    def trap_area(self, size: int) -> Draft:
        self.trap(
            f"전용면적이 꼭 {size}인 것만 고름",
            f"t.exclu_use_ar >= {size} AND t.exclu_use_ar < {size + 1}",
            f"t.exclu_use_ar = {size}",
        )
        return self.trap(
            "전용면적을 반올림해서 고름",
            f"t.exclu_use_ar >= {size} AND t.exclu_use_ar < {size + 1}",
            f"round(t.exclu_use_ar) = {size}",
        )


def out_of_scope(question: str) -> Draft:
    return Draft(question, status=Status.OUT_OF_SCOPE)


@dataclass(frozen=True)
class Template:
    id: str
    aim: str
    fill: Callable[[Draw], Draft]

    @property
    def category(self) -> str:
        return CATEGORIES[self.id[0]]


TEMPLATES: dict[str, Template] = {}


def template(template_id: str, aim: str) -> Callable[[Callable[[Draw], Draft]], Callable[[Draw], Draft]]:
    """틀을 등록한다. 번호의 첫 글자가 범주다."""

    def register(fill: Callable[[Draw], Draft]) -> Callable[[Draw], Draft]:
        if template_id in TEMPLATES or template_id[0] not in CATEGORIES:
            raise ValueError(f"틀 번호가 겹치거나 범주가 없습니다: {template_id}")
        TEMPLATES[template_id] = Template(template_id, aim, fill)
        return fill

    return register
