"""H. 프롬프트가 정하지 않은 곳(v0.3).

시스템 프롬프트 판 3이 정하지 않아 정답 규칙으로 따로 정한 상황(v0.3 결정 8의 ① ~ ⑧)을 묻는다. 상황 하나에 틀이
셋이고 번호순이다(H01 ~ H03이 ①, H22 ~ H24가 ⑧). dev에는 상황마다 틀 하나가 들어간다(build.dev_groups).

질문 글은 그 상황에서 어떻게 답해야 하는지를 말하지 않는다. 정답 규칙은 rules에만 적는다. 틀마다 그 상황이 실제로
벌어지는 값만 쓴다(거래가 없는 달이 있는 동, 값이 같은 순위, 50행을 넘는 표). 그렇지 않은 값은 버린다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from ...answer import Status
from ..draft import (
    EMPTY_GROUPS,
    FIND_APT,
    INT,
    LABEL,
    LIVE_ONLY,
    MEDIAN_DIGITS,
    NO_SUCH_APT,
    OVER_FIFTY,
    PYEONG,
    TEXT,
    TIES,
    TWO_GU_APT,
    UNSAID_DIGITS,
    ZERO_TOTAL,
    Draft,
    real,
    template,
)
from ..draw import (
    DATA_LAST,
    FIRST_YEAR,
    FULL_YEARS,
    LAST_FULL_YEAR,
    MIN_DONG_TRADES,
    PROMPT_EXAMPLE_APT,
    Draw,
    Period,
    month,
    year,
    years,
)
from ..sql import (
    ALL,
    DIRECT,
    HIGHEST,
    LIVE,
    MEAN,
    PRICE_PER_M2,
    YEAR,
    area_of,
    count,
    in_dong,
    in_gu,
    is_apt,
    literal,
    select,
)

# ① 이름으로 찾은 단지가 자료에 없다


# 지어낸 단지 이름. 자료의 어느 단지명에도 들어 있지 않아야 쓴다(nowhere). 아파트 브랜드에 여러 단지가 함께 쓰는 말을
# 붙였다. 처음에는 순우리말로 지었는데, 요즘 서울의 단지명 같지 않다고 작성자가 검수에서 짚어 바꿨다(2026-12-26).
# 두 글자 브랜드(자이, 더샵)는 쓰지 않는다. 그 구에 같은 브랜드의 단지가 있어도 nothing_alike의 세 글자에 걸리지 않는다.
MADE_UP_NAMES = (
    "래미안리버뷰",
    "래미안센트럴",
    "힐스테이트리버뷰",
    "아이파크리버뷰",
    "아이파크포레스트",
    "아이파크센트럴",
    "푸르지오리버뷰",
    "푸르지오포레스트",
    "롯데캐슬리버뷰",
    "롯데캐슬센트럴",
)


def named(name: str) -> str:
    """띄어쓰기를 빼고 볼 때 단지명에 name이 들어 있는 거래."""
    return f"replace(t.apt_nm, ' ', '') LIKE {literal('%' + name + '%')}"


def nowhere(name: str) -> tuple[str, str]:
    """그 이름이 서울 어디에도 없어야 한다. 다른 구에 있는 이름이면 '자료에 없다'고 하기 어렵다."""
    return "서울 어디에도 그 이름의 단지가 없음", f"SELECT (count(*) = 0)::int FROM {ALL} AS t WHERE {named(name)}"


def nothing_alike(gu: str, name: str) -> tuple[str, str]:
    """지어낸 이름과 비슷한 단지가 그 구에 없어야 한다. 있으면 그 단지의 이름을 잘못 적은 것으로 읽을 수 있다.

    이어진 세 글자가 겹치거나, 단지명이 지어낸 이름 안에 통째로 들어 있으면 비슷하다고 본다. 그래서 브랜드나 뒤에 붙은
    말이 같은 단지가 그 구에 하나라도 있으면 묻지 않는다. 영문으로 적힌 브랜드(I-PARK)는 보지 않는다.
    """
    squeezed = "replace(t.apt_nm, ' ', '')"
    parts = [f"strpos({squeezed}, {literal(name[i : i + 3])}) > 0" for i in range(len(name) - 2)]
    alike = " OR ".join([f"strpos({literal(name)}, {squeezed}) > 0", *parts])
    return (
        "그 구에 이름이 비슷한 단지가 없음",
        (
            f"SELECT (count(*) = 0)::int FROM {ALL} AS t JOIN region AS r USING (lawd_cd) "
            f"WHERE {in_gu(gu)} AND ({alike})"
        ),
    )


def no_such_apt(question: str, name: str, *place: str, needs: tuple[tuple[str, str], ...]) -> Draft:
    """정답 SQL은 그 이름의 단지가 묻는 곳에 한 건도 없다는 것을 기간과 해제를 가리지 않고 센다."""
    return Draft(
        question,
        select('count(*) AS "맞는 거래 수"', named(name), *place, table=ALL),
        (INT,),
        status=Status.NO_MATCH,
        rules=(NO_SUCH_APT,),
        needs=(nowhere(name), *needs),
    )


@template("H01", "자료에 없는 단지의 거래 건수. 구만 말한다")
def h01(d: Draw) -> Draft:
    gu, p, name = d.gu(), d.year(), d.pick(MADE_UP_NAMES)
    return no_such_apt(
        f"{gu}의 '{name}' 단지는 {p}에 몇 건 거래됐나요?",
        name,
        in_gu(gu),
        needs=(nothing_alike(gu, name), ("그해 그 구의 거래", count(in_gu(gu), p.has()))),
    )


@template("H02", "자료에 없는 단지의 거래 건수. 동과 면적까지 말한다")
def h02(d: Draw) -> Draft:
    gu, size, name = d.gu(), d.pick((59, 84)), d.pick(MADE_UP_NAMES)
    dong = d.dong(gu, FULL_YEARS)
    where = (in_gu(gu), in_dong(dong))
    return no_such_apt(
        f"{gu} {dong} '{name}' 아파트의 전용 {size}㎡는 {FULL_YEARS} 모두 몇 건 거래됐나요?",
        name,
        *where,
        needs=(nothing_alike(gu, name), ("그 동의 그 면적 거래", count(*where, area_of(size), FULL_YEARS.has()))),
    )


@template("H03", "있는 단지 이름에 없는 차수나 단지 번호를 붙여 묻는 거래 건수")
def h03(d: Draw) -> Draft:
    gu, p = d.gu(), d.year()
    # 이름이 'N차'나 'N단지'로 끝나는 단지를, 번호를 뺀 앞부분과 붙은 말이 같은 것끼리 묶는다.
    families: dict[tuple[str, str, str], set[int]] = {}
    for dong, name in d.pool.rows(
        f"SELECT DISTINCT t.umd_nm, replace(t.apt_nm, ' ', '') FROM {ALL} AS t JOIN region AS r USING (lawd_cd) "
        f"WHERE {in_gu(gu)} ORDER BY 1, 2"
    ):
        match = re.fullmatch(r"(.*[^0-9(])([0-9]{1,2})(차|단지)", name)
        if match and len(match[1]) >= 3 and PROMPT_EXAMPLE_APT not in name:
            families.setdefault((dong, match[1], match[3]), set()).add(int(match[2]))
    dong, base, suffix = d.pick(sorted(families), what="차수나 단지 번호가 붙은 단지")
    number = max(families[dong, base, suffix]) + 1
    asked = f"{base}{number}{suffix}"
    # 그 번호가 다르게 적힌 단지(○○2, ○○(2차), ○○ 2단지)도 서울 어디에도 없어야 한다. 같은 구에는 이름을 줄여
    # 적은 것(앞부분의 끝 두 글자에 그 번호가 붙은 것)도 없어야 한다. 있으면 그 단지를 물은 것으로 읽을 수 있다.
    numbered = f"[(]?{number}([^0-9]|$)"
    squeezed = "replace(t.apt_nm, ' ', '')"
    other_spelling = (
        "그 번호가 다르게 적힌 단지가 없음",
        (
            f"SELECT (count(*) = 0)::int FROM {ALL} AS t JOIN region AS r USING (lawd_cd) "
            f"WHERE {squeezed} ~ {literal('^' + re.escape(base) + numbered)} "
            f"OR ({in_gu(gu)} AND {squeezed} ~ {literal(re.escape(base[-2:]) + numbered)})"
        ),
    )
    # 앞부분 뒤에 다른 말이 붙은 단지(○○아파트3차, ○○센트럴)도 같은 구에 없어야 한다. 그 번호의 단지가 그렇게 적혔거나,
    # 그 번호로 분양한 뒤에 이름을 바꾼 단지일 수 있다. 그러면 그 단지의 건수로 답한 것도 맞는 답이 된다.
    longer_name = (
        "앞부분 뒤에 다른 말이 붙은 단지가 없음",
        (
            f"SELECT (count(*) = 0)::int FROM {ALL} AS t JOIN region AS r USING (lawd_cd) "
            f"WHERE {in_gu(gu)} AND {squeezed} ~ {literal('^' + re.escape(base) + '[^0-9(]')}"
        ),
    )
    return no_such_apt(
        f"{gu} {dong} '{asked}'에서는 {p}에 아파트 매매가 몇 건 있었나요?",
        asked,
        in_gu(gu),
        needs=(other_spelling, longer_name, ("그해 그 동의 거래", count(in_gu(gu), in_dong(dong), p.has()))),
    )


# ② 합계와 비율에서 맞는 거래가 없다


@template("H04", "맞는 거래가 없는 합계. 0으로 답한다")
def h04(d: Draw) -> Draft:
    gu, p = d.gu(), d.month()
    dong = d.dong(gu, FULL_YEARS)
    total = "coalesce(sum(t.deal_amount_manwon), 0)"
    return Draft(
        f"{p}에 {gu} {dong}에서 거래된 아파트의 거래금액을 모두 더하면 몇 만원인가요?",
        select(f'{total} AS "거래금액 합계(만원)"', in_gu(gu), in_dong(dong), p.has()),
        (INT,),
        rules=(LIVE_ONLY, ZERO_TOTAL),
        needs=(("그달 그 구의 거래", count(in_gu(gu), p.has())),),
        zero=True,
    ).trap("합계를 0이 아니라 빈 값으로 둠", total, "sum(t.deal_amount_manwon)")


@template("H05", "분모가 되는 거래가 없는 비율. 값을 낼 수 없다")
def h05(d: Draw) -> Draft:
    # 거래유형은 2021-11 계약분부터 값이 있다. 그 앞을 물으면 '값이 없는 기간'을 묻는 다른 질문이 된다.
    gu, p = d.gu(), d.month(first=(2021, 11))
    dong = d.dong(gu, FULL_YEARS)
    where = (in_gu(gu), in_dong(dong))
    return Draft(
        f"{p}에 {gu} {dong}에서 거래된 아파트 가운데 직거래의 비율은 몇 %인가요? 소수 첫째 자리까지 반올림해 주세요.",
        select('count(*) AS "맞는 거래 수"', *where, p.has()),
        (INT,),
        status=Status.NO_MATCH,
        rules=(LIVE_ONLY, ZERO_TOTAL),
        needs=(
            ("그달 그 구의 거래", count(in_gu(gu), p.has())),
            ("그 동의 직거래", count(*where, DIRECT)),
        ),
    )


@template("H06", "분자만 0인 비율. 0.0으로 답한다")
def h06(d: Draw) -> Draft:
    gu = d.gu()
    dong, y = d.pick(
        d.pool.rows(
            f"SELECT t.umd_nm, {YEAR}::int FROM {LIVE} AS t JOIN region AS r USING (lawd_cd) "
            f"WHERE {in_gu(gu)} AND {years(2022, LAST_FULL_YEAR).has()} "
            f"GROUP BY 1, 2 HAVING count(*) >= {MIN_DONG_TRADES} AND count(*) FILTER (WHERE {DIRECT}) = 0 ORDER BY 1, 2"
        ),
        what="직거래가 없었던 동과 해",
    )
    p = year(y)
    where = (in_gu(gu), in_dong(dong), p.has())
    return Draft(
        f"{p}에 {gu} {dong}에서 거래된 아파트 가운데 직거래의 비율은 몇 %인가요? 소수 첫째 자리까지 반올림해 주세요.",
        select(f'100.0 * count(*) FILTER (WHERE {DIRECT}) / count(*) AS "직거래 비율(%)"', *where),
        (real(1),),
        rules=(LIVE_ONLY, ZERO_TOTAL),
        base=count(*where),
        zero=True,
    )


# ③ 질문이 자릿수를 말하지 않은 나눗셈과 평균


@template("H07", "자릿수를 말하지 않은 ㎡당 금액")
def h07(d: Draw) -> Draft:
    gu, p = d.gu(), d.half()
    dong = d.dong(gu, p)
    where = (in_gu(gu), in_dong(dong), p.has())
    return (
        Draft(
            f"{p} {gu} {dong} 아파트의 ㎡당 거래금액은 평균 몇 만원인가요? 거래마다 거래금액을 전용면적으로 나눈 뒤 "
            "평균해 주세요.",
            select(f'avg({PRICE_PER_M2}) AS "㎡당 평균 거래금액(만원)"', *where),
            (real(0),),
            rules=(LIVE_ONLY, UNSAID_DIGITS),
            base=count(*where),
        )
        .trap("금액 합을 면적 합으로 나눔", f"avg({PRICE_PER_M2})", "sum(t.deal_amount_manwon) / sum(t.exclu_use_ar)")
        .trap_cancelled()
    )


@template("H08", "자릿수를 말하지 않은 평당 금액")
def h08(d: Draw) -> Draft:
    gu, p = d.gu(), d.quarter()
    where = (in_gu(gu), p.has())
    per_pyeong = "t.deal_amount_manwon / (t.exclu_use_ar / 3.3058)"
    return (
        Draft(
            f"{p} {gu} 아파트의 평당 거래금액은 평균 몇 만원인가요? 거래마다 거래금액을 평수로 나눈 뒤 평균해 주세요.",
            select(f'avg({per_pyeong}) AS "평당 평균 거래금액(만원)"', *where),
            (real(0),),
            rules=(LIVE_ONLY, PYEONG, UNSAID_DIGITS),
            base=count(*where),
        )
        .trap("평으로 바꾸지 않고 ㎡당 금액을 냄", per_pyeong, PRICE_PER_M2)
        .trap("한 평을 3.3㎡로 셈", "3.3058", "3.3")
        .trap_cancelled()
    )


@template("H09", "자릿수를 말하지 않은 평균 면적과 평균 층")
def h09(d: Draw) -> Draft:
    gu, p = d.gu(), d.year()
    dong = d.dong(gu, p)
    where = (in_gu(gu), in_dong(dong), p.has())
    return Draft(
        f"{p}에 {gu} {dong}에서 거래된 아파트의 평균 전용면적은 몇 ㎡이고 평균 층은 몇 층인가요?",
        select('avg(t.exclu_use_ar) AS "평균 전용면적(㎡)", avg(t.floor) AS "평균 층"', *where),
        (real(1), real(1)),
        rules=(LIVE_ONLY, UNSAID_DIGITS),
        base=count(*where),
    ).trap_sql(
        "정수로 반올림함",
        select('round(avg(t.exclu_use_ar)) AS "평균 전용면적(㎡)", round(avg(t.floor)) AS "평균 층"', *where),
    )


# ④ 소수 자리로 묻는 중앙값. percentile_cont의 값은 double precision이라 round(값, 자릿수)가 오류를 낸다


def median_of(value: str) -> str:
    """value의 중앙값. numeric으로 바꿔 둔다.

    percentile_cont는 double precision으로 계산해서 84.925가 84.92499999999999로 나오기도 한다. 그대로 정답으로 삼으면
    반올림의 경계에서 채점이 한쪽 값만 받는다(차이가 0.005를 아주 조금 넘는다). numeric으로 바꾸면 유효 숫자 15자리로
    정리되어 경계의 두 값을 모두 받는다(정답 규칙 ④).
    """
    return f"(percentile_cont(0.5) WITHIN GROUP (ORDER BY {value}))::numeric"


@template("H10", "전용면적의 중앙값을 소수 둘째 자리까지")
def h10(d: Draw) -> Draft:
    gu, p = d.gu(), d.half()
    dong = d.dong(gu, p)
    where = (in_gu(gu), in_dong(dong), p.has())
    return Draft(
        f"{p}에 {gu} {dong}에서 거래된 아파트의 전용면적 중앙값은 몇 ㎡인가요? 소수 둘째 자리까지 반올림해 주세요.",
        select(f'{median_of("t.exclu_use_ar")} AS "전용면적 중앙값(㎡)"', *where),
        (real(2),),
        rules=(LIVE_ONLY, MEDIAN_DIGITS),
        base=count(*where),
    ).trap("가운데 두 값을 평균하지 않고 앞의 값을 고름", "percentile_cont", "percentile_disc")


@template("H11", "㎡당 금액의 중앙값을 소수 첫째 자리까지")
def h11(d: Draw) -> Draft:
    gu, p = d.gu(), d.month()
    where = (in_gu(gu), p.has())
    return (
        Draft(
            f"{p} {gu} 아파트의 ㎡당 거래금액의 중앙값은 몇 만원인가요? 거래마다 거래금액을 전용면적으로 나눈 값의 "
            "중앙값을 구하고, 소수 첫째 자리까지 반올림해 주세요.",
            select(f'{median_of(PRICE_PER_M2)} AS "㎡당 거래금액 중앙값(만원)"', *where),
            (real(1),),
            rules=(LIVE_ONLY, MEDIAN_DIGITS),
            base=count(*where),
        )
        .trap(
            "금액의 중앙값을 면적의 중앙값으로 나눔",
            median_of(PRICE_PER_M2),
            f"{median_of('t.deal_amount_manwon')} / {median_of('t.exclu_use_ar')}",
        )
        .trap_cancelled()
    )


@template("H12", "억원으로 바꾼 중앙값을 소수 둘째 자리까지")
def h12(d: Draw) -> Draft:
    gu, p = d.gu(), d.year()
    dong = d.dong(gu, p)
    where = (in_gu(gu), in_dong(dong), p.has())
    return Draft(
        f"{p}에 {gu} {dong}에서 거래된 아파트의 거래금액 중앙값은 몇 억원인가요? 소수 둘째 자리까지 반올림해 주세요.",
        select(f'{median_of("t.deal_amount_manwon")} / 10000.0 AS "거래금액 중앙값(억원)"', *where),
        (real(2),),
        rules=(LIVE_ONLY, MEDIAN_DIGITS),
        base=count(*where),
    ).trap_cancelled()


# ⑤ 집계한 순위에서 값이 같다. 이름의 내림차순으로 가른 표가 정답과 다른 값만 쓴다. 그래야 동률이 답을 가른다


@template("H13", "값이 같은 동이 있는 건수 순위")
def h13(d: Draw) -> Draft:
    gu, p, n = d.gu(), d.month(), d.pick((3, 4, 5))
    tail = f"GROUP BY t.umd_nm\nORDER BY count(*) DESC, t.umd_nm\nLIMIT {n}"
    return Draft(
        f"{p}에 {gu}에서 아파트 매매가 가장 많았던 법정동 {n}곳을 많은 순서로 알려 주세요. 동 이름과 건수를 적어 주세요.",
        select('t.umd_nm AS "법정동", count(*) AS "거래 건수"', in_gu(gu), p.has(), tail=tail),
        (TEXT, INT),
        row_count=n,
        rules=(LIVE_ONLY, TIES),
    ).trap("값이 같은 동을 이름의 내림차순으로 가름", "t.umd_nm\nLIMIT", "t.umd_nm DESC\nLIMIT")


@template("H14", "값이 같은 단지가 있는 건수 순위")
def h14(d: Draw) -> Draft:
    gu, p, n = d.gu(), d.year(), d.pick((3, 4))
    dong = d.dong(gu, p)
    tail = f"GROUP BY t.apt_seq\nORDER BY count(*) DESC, min(t.apt_nm), t.apt_seq\nLIMIT {n}"
    return Draft(
        f"{p}에 {gu} {dong}에서 가장 많이 거래된 아파트 단지 {n}곳을 많은 순서로 알려 주세요. 단지명과 건수를 적어 주세요.",
        select('min(t.apt_nm) AS "단지명", count(*) AS "거래 건수"', in_gu(gu), in_dong(dong), p.has(), tail=tail),
        (TEXT, INT),
        row_count=n,
        rules=(LIVE_ONLY, TIES),
    ).trap(
        "값이 같은 단지를 이름의 내림차순으로 가름",
        "min(t.apt_nm), t.apt_seq\nLIMIT",
        "min(t.apt_nm) DESC, t.apt_seq DESC\nLIMIT",
    )


@template("H15", "최고가가 같은 단지가 있는 순위")
def h15(d: Draw) -> Draft:
    gu, p, n = d.gu(), d.year(), d.pick((3, 5))
    tail = f"GROUP BY t.apt_seq\nORDER BY {HIGHEST} DESC, min(t.apt_nm), t.apt_seq\nLIMIT {n}"
    return Draft(
        f"{p}에 {gu}에서 거래된 아파트 단지마다 최고 거래금액을 구해 높은 순서로 {n}곳을 알려 주세요. "
        "단지명과 최고 거래금액(만원)을 적어 주세요.",
        select(f'min(t.apt_nm) AS "단지명", {HIGHEST} AS "최고 거래금액(만원)"', in_gu(gu), p.has(), tail=tail),
        (TEXT, INT),
        row_count=n,
        rules=(LIVE_ONLY, TIES),
    ).trap(
        "값이 같은 단지를 이름의 내림차순으로 가름",
        "min(t.apt_nm), t.apt_seq\nLIMIT",
        "min(t.apt_nm) DESC, t.apt_seq DESC\nLIMIT",
    )


# ⑥ 거래가 없는 묶음. 월, 분기, 연 묶음은 모든 묶음을, 구별 표는 25개 구를 모두 행으로 둔다


def per_group(groups: str, key: str, value: str, trades: str, *, by: str) -> str:
    """groups의 묶음마다 한 행. trades는 묶을 거래를 고르는 SELECT이고, 거래가 없는 묶음도 행으로 남는다."""
    return (
        f"SELECT {key}, {value}\nFROM {groups}\nLEFT JOIN (\n    "
        + trades.replace("\n", "\n    ")
        + f"\n) AS t USING ({by})\nGROUP BY 1\nORDER BY 1"
    )


@template("H16", "거래가 없는 달이 있는 월별 건수 12행")
def h16(d: Draw) -> Draft:
    gu, p = d.gu(), d.year()
    dong = d.pick(
        [
            row[0]
            for row in d.pool.rows(
                f"SELECT t.umd_nm FROM {LIVE} AS t JOIN region AS r USING (lawd_cd) WHERE {in_gu(gu)} AND {p.has()} "
                "GROUP BY 1 HAVING count(*) >= 12 AND count(DISTINCT t.deal_ym) < 12 ORDER BY 1"
            )
        ],
        what="거래가 없는 달이 있는 동",
    )
    where = (in_gu(gu), in_dong(dong), p.has())
    months = (
        f"(\n    SELECT to_char(make_date({p.start.year}, month, 1), 'YYYYMM') AS deal_ym\n"
        "    FROM generate_series(1, 12) AS month\n) AS months"
    )
    return Draft(
        f"{p} {gu} {dong}의 아파트 매매 건수를 월별로 알려 주세요. 1월부터 순서대로 적어 주세요.",
        per_group(
            months,
            'months.deal_ym AS "계약월"',
            'count(t.apt_seq) AS "거래 건수"',
            select("t.deal_ym, t.apt_seq", *where),
            by="deal_ym",
        ),
        (LABEL, INT),
        row_count=12,
        rules=(LIVE_ONLY, EMPTY_GROUPS),
        gaps=True,
    ).trap_sql(
        "거래가 있는 달만 적음",
        select('t.deal_ym AS "계약월", count(*) AS "거래 건수"', *where, tail="GROUP BY 1\nORDER BY 1"),
    )


@template("H17", "거래가 없는 분기가 있는 분기별 평균 4행")
def h17(d: Draw) -> Draft:
    gu, p = d.gu(), d.year()
    quarter = "extract(quarter FROM t.deal_date)"
    apt = d.apt(gu, p, having=f"count(DISTINCT {quarter}) < 4")
    where = (is_apt(apt.seq), p.has())
    return Draft(
        f"{gu} {apt.dong} '{apt.called}' 단지의 {p} 평균 거래금액을 분기별로 알려 주세요. 1분기부터 순서대로 적어 "
        "주세요. 단위는 만원이고 정수로 반올림해 주세요.",
        per_group(
            "generate_series(1, 4) AS quarter",
            'quarter AS "분기"',
            f'{MEAN} AS "평균 거래금액(만원)"',
            select(f"{quarter} AS quarter, t.deal_amount_manwon", *where),
            by="quarter",
        ),
        (LABEL, real(0)),
        row_count=4,
        rules=(LIVE_ONLY, FIND_APT, EMPTY_GROUPS),
        gaps=True,
    ).trap_sql(
        "거래가 있는 분기만 적음",
        select(f'{quarter} AS "분기", {MEAN} AS "평균 거래금액(만원)"', *where, tail="GROUP BY 1\nORDER BY 1"),
    )


@template("H18", "거래가 없는 구가 있는 구별 건수 25행")
def h18(d: Draw) -> Draft:
    p, low = d.year(), d.pick((30, 40, 50))
    where = (f"t.deal_amount_manwon >= {low * 10_000}", p.has())
    return Draft(
        f"{p}에 {low}억원 이상에 거래된 아파트 매매 건수를 구별로 알려 주세요. 구 이름의 가나다순으로 적어 주세요.",
        per_group(
            "region AS r",
            'r.sgg_nm AS "구"',
            'count(t.apt_seq) AS "거래 건수"',
            select("t.lawd_cd, t.apt_seq", *where),
            by="lawd_cd",
        ),
        (TEXT, INT),
        row_count=25,
        rules=(LIVE_ONLY, EMPTY_GROUPS),
        needs=(("그런 거래가 있는 구가 셋 이상", select("(count(DISTINCT t.lawd_cd) >= 3)::int", *where)),),
        max_rows=25,
        gaps=True,
    ).trap_sql(
        "거래가 있는 구만 적음",
        select('r.sgg_nm AS "구", count(*) AS "거래 건수"', *where, tail="GROUP BY 1\nORDER BY 1"),
    )


# ⑦ 50행을 넘는 집계 표. 물은 순서의 앞 50행이 정답이다. 거래가 없는 묶음이 끼지 않는 값만 쓴다(⑥과 섞이지 않게)

FIFTY = 50


def more_than_fifty(table: str) -> tuple[str, str]:
    return "표가 50행을 넘음", f"SELECT (count(*) > {FIFTY})::int FROM (\n{table}\n) AS whole"


@template("H19", "50행을 넘는 월별 건수")
def h19(d: Draw) -> Draft:
    gu, first = d.gu(), d.pick((2020, 2021))
    p = Period(f"{first}년 1월부터 {DATA_LAST[0]}년 {DATA_LAST[1]}월까지", year(first).start, month(*DATA_LAST).end)
    months = 12 * (DATA_LAST[0] - first) + DATA_LAST[1]
    whole = select('t.deal_ym AS "계약월", count(*) AS "거래 건수"', in_gu(gu), p.has(), tail="GROUP BY 1\nORDER BY 1")
    return Draft(
        f"{gu}의 아파트 매매 건수를 {p} 월별로 알려 주세요. 이른 달부터 순서대로 적어 주세요.",
        f"{whole}\nLIMIT {FIFTY}",
        (LABEL, INT),
        row_count=FIFTY,
        rules=(LIVE_ONLY, OVER_FIFTY),
        needs=(
            more_than_fifty(whole),
            ("거래가 없는 달이 없음", select(f"(count(DISTINCT t.deal_ym) = {months})::int", in_gu(gu), p.has())),
        ),
        max_rows=FIFTY,
    ).trap("마지막 달부터 50행을 적음", "ORDER BY 1\nLIMIT", "ORDER BY 1 DESC\nLIMIT")


@template("H20", "50행을 넘는 동별 건수")
def h20(d: Draw) -> Draft:
    p = d.year()
    whole = select(
        'r.sgg_nm AS "구", t.umd_nm AS "법정동", count(*) AS "거래 건수"', p.has(), tail="GROUP BY 1, 2\nORDER BY 1, 2"
    )
    return Draft(
        f"{p} 서울의 아파트 매매 건수를 법정동별로 알려 주세요. 구 이름의 가나다순으로, 같은 구 안에서는 동 이름의 "
        "가나다순으로 한 행씩 적어 주세요. 구 이름과 동 이름과 건수를 적어 주세요.",
        f"{whole}\nLIMIT {FIFTY}",
        (TEXT, TEXT, INT),
        row_count=FIFTY,
        rules=(LIVE_ONLY, OVER_FIFTY),
        needs=(more_than_fifty(whole),),
        max_rows=FIFTY,
    ).trap("건수가 많은 순서로 50행을 적음", "ORDER BY 1, 2\nLIMIT", "ORDER BY 3 DESC, 1, 2\nLIMIT")


@template("H21", "50행을 넘는 구별·연도별 건수")
def h21(d: Draw) -> Draft:
    first, last = d.pick((FIRST_YEAR, FIRST_YEAR + 1)), d.pick((LAST_FULL_YEAR - 1, LAST_FULL_YEAR))
    size, p = d.pick((60, 85)), years(first, last)
    where = (f"t.exclu_use_ar <= {size}", p.has())
    whole = select(
        f'r.sgg_nm AS "구", {YEAR} AS "연도", count(*) AS "거래 건수"', *where, tail="GROUP BY 1, 2\nORDER BY 1, 2"
    )
    cells = 25 * (last - first + 1)
    return Draft(
        f"전용면적 {size}㎡ 이하 아파트의 매매 건수를 {p} 구별, 연도별로 알려 주세요. 구 이름의 가나다순으로, "
        "같은 구 안에서는 연도순으로 한 행씩 적어 주세요. 구 이름과 연도와 건수를 적어 주세요.",
        f"{whole}\nLIMIT {FIFTY}",
        (TEXT, LABEL, INT),
        row_count=FIFTY,
        rules=(LIVE_ONLY, OVER_FIFTY),
        needs=(
            more_than_fifty(whole),
            ("거래가 없는 구와 해가 없음", f"SELECT (count(*) = {cells})::int FROM (\n{whole}\n) AS whole"),
        ),
        max_rows=FIFTY,
    ).trap("연도순을 구 이름보다 먼저 둠", "ORDER BY 1, 2\nLIMIT", "ORDER BY 2, 1\nLIMIT")


# ⑧ 거래가 두 구에 적힌 단지 번호. 질문이 구를 말하지 않으면 거래를 모두 센다
#
# 규칙의 나머지 절반('구를 말하면 그 구의 거래만 센다')은 묻지 않는다. 다른 구로 적힌 행도 도로명 주소의 구는 그 단지의
# 다른 거래와 같다. 규칙대로 센 값이 그 단지의 거래 수와 달라서, 바르게 다 센 답을 틀렸다고 채점하게 된다.


@dataclass(frozen=True)
class TwoGuApt:
    seq: str
    name: str
    dong: str
    gus: tuple[str, ...]  # 거래가 많은 구부터


def two_gu_apt(d: Draw) -> TwoGuApt:
    """거래가 두 구에 적힌 단지 가운데 동 안에서 이름으로 하나만 찾아지는 것 하나."""
    rows = d.pool.rows(
        f"SELECT t.apt_seq, min(t.apt_nm), min(t.umd_nm), r.sgg_nm, count(*) FROM {ALL} AS t "
        f"JOIN region AS r USING (lawd_cd) WHERE t.apt_seq IN ("
        f"SELECT apt_seq FROM {ALL} GROUP BY apt_seq HAVING count(DISTINCT lawd_cd) > 1 AND count(DISTINCT umd_nm) = 1"
        ") GROUP BY 1, 4 ORDER BY 1, 5 DESC, 4"
    )
    found: dict[str, TwoGuApt] = {}
    for seq, name, dong, gu, _ in rows:
        known = found.get(seq)
        found[seq] = TwoGuApt(seq, name, dong, (*known.gus, gu) if known else (gu,))
    usable = []
    for apt in found.values():
        if re.search(r"[()\[\]]", apt.name) or PROMPT_EXAMPLE_APT in apt.name:
            continue
        same_name = d.pool.number(
            f"SELECT count(DISTINCT t.apt_seq) FROM {ALL} AS t "
            f"WHERE {in_dong(apt.dong)} AND t.apt_nm LIKE {literal('%' + apt.name + '%')}"
        )
        if same_name == 1:
            usable.append(apt)
    return d.pick(usable, what="거래가 두 구에 적힌 단지")


def some_period(d: Draw) -> Period:
    return d.pick((FULL_YEARS, *(year(y) for y in range(FIRST_YEAR, LAST_FULL_YEAR + 1))))


def traded_in_each_gu(apt: TwoGuApt, p: Period) -> tuple[tuple[str, str], ...]:
    """두 구에 모두 그 기간의 거래가 있어야 구를 가르는지에 따라 답이 달라진다."""
    return tuple((f"{gu}에 적힌 거래", count(is_apt(apt.seq), in_gu(gu), p.has())) for gu in apt.gus)


@template("H22", "거래가 두 구에 적힌 단지의 건수. 구를 말하지 않는다")
def h22(d: Draw) -> Draft:
    apt, p = two_gu_apt(d), some_period(d)
    return Draft(
        f"{apt.dong}의 '{apt.name}' 단지는 {p}에 모두 몇 건 거래됐나요?"
        if p is not FULL_YEARS
        else f"{apt.dong}의 '{apt.name}' 단지는 {p} 모두 몇 건 거래됐나요?",
        select('count(*) AS "거래 건수"', is_apt(apt.seq), p.has()),
        (INT,),
        rules=(LIVE_ONLY, FIND_APT, TWO_GU_APT),
        needs=traded_in_each_gu(apt, p),
    ).trap_sql("한 구에 적힌 거래만 셈", select('count(*) AS "거래 건수"', is_apt(apt.seq), in_gu(apt.gus[0]), p.has()))


@template("H23", "거래가 두 구에 적힌 단지의 금액 합계. 구를 말하지 않는다")
def h23(d: Draw) -> Draft:
    apt, p = two_gu_apt(d), some_period(d)
    total = 'sum(t.deal_amount_manwon) AS "거래금액 합계(만원)"'
    return Draft(
        f"{p if p is FULL_YEARS else f'{p}에'} {apt.dong} '{apt.name}' 단지에서 거래된 아파트의 "
        "거래금액을 모두 더하면 몇 만원인가요?",
        select(total, is_apt(apt.seq), p.has()),
        (INT,),
        rules=(LIVE_ONLY, FIND_APT, TWO_GU_APT),
        needs=traded_in_each_gu(apt, p),
    ).trap_sql("한 구에 적힌 거래만 더함", select(total, is_apt(apt.seq), in_gu(apt.gus[0]), p.has()))


@template("H24", "거래가 두 구에 적힌 단지의 평균. 구를 말하지 않는다")
def h24(d: Draw) -> Draft:
    apt, p = two_gu_apt(d), some_period(d)
    where = (is_apt(apt.seq), p.has())
    return Draft(
        f"{apt.dong} '{apt.name}' 단지의 {p} 평균 거래금액은 몇 만원인가요? 정수로 반올림해 주세요.",
        select(f'{MEAN} AS "평균 거래금액(만원)"', *where),
        (real(0),),
        rules=(LIVE_ONLY, FIND_APT, TWO_GU_APT),
        base=count(*where),
        min_base=5,
        needs=traded_in_each_gu(apt, p),
    ).trap_sql(
        "한 구에 적힌 거래만 평균함",
        select(f'{MEAN} AS "평균 거래금액(만원)"', is_apt(apt.seq), in_gu(apt.gus[0]), p.has()),
    )
