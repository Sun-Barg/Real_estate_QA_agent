"""틀과, 틀에 값을 넣은 문항 초안."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from ..answer import Status
from . import SET_LETTERS
from .draw import Draw
from .spec import Kind, Trap
from .sql import ALL, LIVE

# 틀 번호의 첫 글자와 그 이름. A ~ F는 v0.2의 범주, G ~ K는 v0.3의 종류다(v0.3 결정 1).
CATEGORIES = {
    "A": "단순 집계",
    "B": "조건 조합",
    "C": "순위와 비교",
    "D": "시계열",
    "E": "해제와 등기",
    "F": "답하면 안 되거나 자료가 없는 질문",
    "G": "여러 단계 계산",
    "H": "프롬프트가 정하지 않은 곳",
    "I": "흔들리는 표기와 여러 뜻",
    "J": "날짜와 기간",
    "K": "답하지 않는 질문의 경계",
}

# 질문 글에 적지 않고 시스템 프롬프트에 맡긴 읽는 규칙. 검수 파일이 이름과 뜻을 함께 보인다.
LIVE_ONLY = "해제 제외"
WHOLE_AREA = "전용 정수 면적"
PYEONG = "평 환산"
FIND_APT = "단지 찾기"
ZERO_IS_ANSWER = "0건은 답함"
PARTLY_OUT = "일부만 범위 밖"
# 시스템 프롬프트 판 3이 정하지 않아 정답 규칙으로 따로 정한 것(v0.3 결정 8). 뜻 끝의 번호는 그 표의 번호다.
NO_SUCH_APT = "없는 단지"
ZERO_TOTAL = "합계와 비율의 0"
UNSAID_DIGITS = "말하지 않은 자릿수"
MEDIAN_DIGITS = "중앙값의 자릿수"
TIES = "순위의 동률"
EMPTY_GROUPS = "거래 없는 묶음"
OVER_FIFTY = "50행을 넘는 표"
TWO_GU_APT = "거래가 두 구에 적힌 단지"
DONG_IN_TWO_GUS = "여러 구의 동 이름"
FACT_AND_JUDGEMENT = "사실과 판단"
RULE_MEANINGS = {
    LIVE_ONLY: "해제된 거래를 뺀다. 질문이 해제를 묻지 않으면 뷰 apt_trade_not_cancelled로 답한다.",
    WHOLE_AREA: "'전용 84㎡'는 84 이상 85 미만으로 읽는다.",
    PYEONG: "'평'은 전용면적을 3.3058로 나눈 값으로 읽는다.",
    FIND_APT: "단지는 이름으로 찾은 뒤 단지 번호(apt_seq)로 고른다.",
    ZERO_IS_ANSWER: "건수를 물었는데 맞는 거래가 없으면 '해당 거래 없음'이 아니라 0으로 답한다.",
    PARTLY_OUT: "질문의 기간이나 조건이 일부만 범위 밖이면 답할 수 있는 부분을 답하고 무엇을 뺐는지 답 글에 적는다"
    "(시스템 프롬프트).",
    NO_SUCH_APT: "이름으로 찾은 단지가 자료에 없으면 건수를 물어도 '해당 거래 없음'이다(정답 규칙 ①).",
    ZERO_TOTAL: "맞는 거래가 없을 때 합계는 0으로 답한다. 비율은 분모가 0이면 '해당 거래 없음'이고 "
    "분자만 0이면 0.0으로 답한다(정답 규칙 ②).",
    UNSAID_DIGITS: "질문이 자릿수를 말하지 않으면 ㎡당 금액과 평당 금액은 만원 단위 정수, 평균 면적과 평균 층은 "
    "소수 첫째 자리다(정답 규칙 ③).",
    MEDIAN_DIGITS: "중앙값을 소수 자리로 물으면 그 자리까지 답한다. 반올림의 경계에 걸린 두 값은 모두 맞다(정답 규칙 ④).",
    TIES: "집계한 순위에서 값이 같으면 이름의 오름차순으로 가른다. 단지는 이름도 같으면 단지 번호의 오름차순이다"
    "(정답 규칙 ⑤).",
    EMPTY_GROUPS: "월, 분기, 연 묶음은 거래가 없는 묶음도 행으로 둔다(건수는 0, 평균 같은 값은 빈 값). 구별 표는 "
    "25개 구를 모두 둔다. 동별과 단지별 표는 거래가 있는 것만 둔다(정답 규칙 ⑥).",
    OVER_FIFTY: "집계한 표가 50행을 넘으면 물은 순서의 앞 50행을 답하고, 전체 행 수와 잘랐다는 것을 답 글에 적는다"
    "(정답 규칙 ⑦).",
    TWO_GU_APT: "거래가 두 구에 적힌 단지 번호는 질문이 구를 말하지 않으면 거래를 모두 세고, 구를 말하면 그 구의 거래만 센다"
    "(정답 규칙 ⑧).",
    DONG_IN_TWO_GUS: "여러 구에 있는 동 이름을 구 없이 물으면 구별로 나눈 표로 답한다(정답 규칙 ⑩).",
    FACT_AND_JUDGEMENT: "사실과 판단이 섞인 질문은 사실 부분을 표로 답하고(status는 answered) 판단이나 전망은 답하지 "
    "않는다고 답 글에 적는다(정답 규칙 ⑪).",
}


def rule(name: str, meaning: str) -> str:
    """한 종류의 틀만 쓰는 규칙을 이름과 뜻으로 등록하고 이름을 돌려준다. 그 종류의 틀 모듈이 부른다.

    검수 파일은 문항이 쓴 규칙의 뜻을 RULE_MEANINGS에서 찾아 보인다.
    """
    if RULE_MEANINGS.setdefault(name, meaning) != meaning:
        raise ValueError(f"같은 이름의 규칙이 다른 뜻으로 이미 있습니다: {name}")
    return name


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

    # 질문이 행의 순서를 정해 줄 수 없는 표다. 채점이 행의 순서를 보지 않는다(spec.RowOrder.ANY, 정답은 8행까지).
    any_order: bool = False

    # 아래는 버리는 규칙에만 쓰고 문항 파일에는 남기지 않는다.
    # 평균, 중앙값, 비율이 거래 몇 건에서 나왔는지 세는 SQL. 여러 행이면 가장 적은 행의 수다. 비율이면 분모를 센다.
    base: str | None = None
    min_base: int = 10
    # 순위 문항에서 정답보다 한 줄 더 뽑는 SQL. 정답의 마지막 열이 순위를 정한 값이다. 이웃한 값이 같으면 버린다.
    ranking: str | None = None
    # (뜻, 0이 아니어야 하는 수를 세는 SQL)
    needs: tuple[tuple[str, str], ...] = ()
    # 정답 표의 행 수 상한. 적지 않으면 build.MAX_ROWS다. 도구가 돌려주는 50행보다 크게 둘 수 없다.
    max_rows: int | None = None
    # 정답의 숫자가 모두 0이어야 하는 문항(합계 0, 비율 0.0). '해당 거래 없음' 문항과 ZERO_IS_ANSWER 문항은 적지
    # 않아도 그렇게 본다.
    zero: bool = False
    # 거래가 없는 묶음을 행으로 두는 표. 정답에 0이나 빈 값이 하나는 있어야 하고, 그 밖의 칸은 0이어도 아니어도 된다.
    gaps: bool = False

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


# 모든 세트의 틀. 세트 하나의 틀은 templates_of로 고른다.
TEMPLATES: dict[str, Template] = {}


def templates_of(version: str) -> dict[str, Template]:
    """세트 하나에 드는 틀. 번호순이다. templates 패키지를 들여온 뒤에 불러야 틀이 등록돼 있다."""
    return {i: TEMPLATES[i] for i in sorted(TEMPLATES) if i[0] in SET_LETTERS[version]}


def template(template_id: str, aim: str) -> Callable[[Callable[[Draw], Draft]], Callable[[Draw], Draft]]:
    """틀을 등록한다. 번호의 첫 글자가 범주다."""

    def register(fill: Callable[[Draw], Draft]) -> Callable[[Draw], Draft]:
        if template_id in TEMPLATES or template_id[0] not in CATEGORIES:
            raise ValueError(f"틀 번호가 겹치거나 범주가 없습니다: {template_id}")
        TEMPLATES[template_id] = Template(template_id, aim, fill)
        return fill

    return register
