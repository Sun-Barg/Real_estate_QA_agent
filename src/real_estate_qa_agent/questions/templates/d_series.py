"""D. 시계열: 달, 분기, 해마다 묶거나 두 때를 견준다.

달과 해를 적은 열은 채점하지 않는다(LABEL). 202401, 1, 1월처럼 적는 법이 여럿이라, 글자가 완전히 같아야 한다는
규칙을 걸면 값이 맞아도 틀린 답이 된다. 질문이 순서를 정해 주므로 값을 차례대로 견준다.
"""

from __future__ import annotations

from ..draft import FIND_APT, INT, LABEL, LIVE_ONLY, TEXT, WHOLE_AREA, Draft, real, template
from ..draw import FULL_YEARS, Draw, half, month, year, years
from ..sql import HIGHEST, MEAN, MEDIAN, YEAR, area_of, count, in_gu, is_apt, select, smallest_group, with_step

BY_FIRST = "GROUP BY 1\nORDER BY 1"
BY_MONTH = "GROUP BY t.deal_ym\nORDER BY t.deal_ym"


@template("D01", "월별 건수 12행")
def d01(d: Draw) -> Draft:
    gu, p = d.gu(), d.year()
    return Draft(
        f"{p} {gu}의 월별 아파트 매매 건수를 1월부터 12월까지 달마다 한 행씩 알려 주세요.",
        select('t.deal_ym AS "계약월", count(*) AS "거래 건수"', in_gu(gu), p.has(), tail=BY_MONTH),
        (LABEL, INT),
        row_count=12,
        rules=(LIVE_ONLY,),
    ).trap_cancelled()


@template("D02", "연도별 건수 6행")
def d02(d: Draw) -> Draft:
    gu = d.gu()
    return Draft(
        f"{gu}의 아파트 매매 건수를 {FULL_YEARS} 해마다 한 행씩 알려 주세요.",
        select(f'{YEAR} AS "연도", count(*) AS "거래 건수"', in_gu(gu), FULL_YEARS.has(), tail=BY_FIRST),
        (LABEL, INT),
        row_count=6,
        rules=(LIVE_ONLY,),
    ).trap_cancelled()


@template("D03", "분기로 묶은 평균 4행")
def d03(d: Draw) -> Draft:
    gu, p = d.gu(), d.year()
    quarter = "extract(quarter FROM t.deal_date)"
    return Draft(
        f"{p} {gu} 아파트의 평균 거래금액을 1분기부터 4분기까지 분기마다 한 행씩 알려 주세요. 단위는 만원이고 정수로 "
        "반올림해 주세요.",
        select(f'{quarter} AS "분기", {MEAN} AS "평균 거래금액(만원)"', in_gu(gu), p.has(), tail=BY_FIRST),
        (LABEL, real(0)),
        row_count=4,
        rules=(LIVE_ONLY,),
        base=smallest_group(quarter, in_gu(gu), p.has()),
    ).trap_cancelled()


@template("D04", "건수가 가장 많았던 달과 그 건수")
def d04(d: Draw) -> Draft:
    gu, p = d.gu(), d.year()

    def top(limit: int) -> str:
        return select(
            'extract(month FROM t.deal_date) AS "월", count(*) AS "거래 건수"',
            in_gu(gu),
            p.has(),
            tail=f"GROUP BY 1\nORDER BY count(*) DESC\nLIMIT {limit}",
        )

    return Draft(
        f"{p}에 {gu}에서 아파트 매매가 가장 많았던 달은 몇 월이고 몇 건이었나요? 달은 1부터 12까지의 숫자로, 건수와 "
        "함께 한 행에 적어 주세요.",
        top(1),
        (INT, INT),
        rules=(LIVE_ONLY,),
        ranking=top(2),
    ).trap_cancelled()


@template("D05", "전년 대비 증감률과 부호")
def d05(d: Draw) -> Draft:
    gu, y = d.gu(), d.year_number(first=2021)
    before, after = year(y - 1), year(y)
    counts = select(
        f"count(*) FILTER (WHERE {before.has()}) AS before,\n       count(*) FILTER (WHERE {after.has()}) AS after",
        in_gu(gu),
    )
    return (
        Draft(
            f"{y}년 {gu}의 아파트 매매 건수는 전년보다 몇 퍼센트 늘거나 줄었나요? 줄었으면 음수로, 소수 첫째 자리까지 "
            "반올림해 주세요.",
            with_step("counts", counts, 'SELECT 100.0 * (after - before) / before AS "증감률(%)"\nFROM counts'),
            (real(1),),
            rules=(LIVE_ONLY,),
            base=count(in_gu(gu), before.has()),
        )
        .trap("전년이 아니라 올해 건수로 나눔", "/ before", "/ after")
        .trap_cancelled()
    )


@template("D06", "연도별 최고가 5행")
def d06(d: Draw) -> Draft:
    gu, p = d.gu(), years(2021, 2025)
    return Draft(
        f"{gu}에서 {p} 해마다 가장 비싸게 거래된 아파트의 금액을 연도순으로 한 행씩 알려 주세요. 단위는 만원입니다.",
        select(f'{YEAR} AS "연도", {HIGHEST} AS "최고 거래금액(만원)"', in_gu(gu), p.has(), tail=BY_FIRST),
        (LABEL, INT),
        row_count=5,
        rules=(LIVE_ONLY,),
    )


@template("D07", "서울 전체의 월별 중앙값 6행")
def d07(d: Draw) -> Draft:
    p, size = d.half(), d.pick((59, 84))
    where = (area_of(size), p.has())
    return Draft(
        f"{p} 서울 전체의 전용 {size}㎡ 아파트 거래금액 중앙값을 달마다 한 행씩, 이른 달부터 알려 주세요. 단위는 만원이고 "
        "정수로 반올림해 주세요.",
        select(f't.deal_ym AS "계약월",\n       {MEDIAN} AS "거래금액 중앙값(만원)"', *where, tail=BY_MONTH),
        (LABEL, real(0)),
        row_count=6,
        rules=(LIVE_ONLY, WHOLE_AREA),
        base=smallest_group("t.deal_ym", *where),
    ).trap_cancelled()


@template("D08", "단지 하나의 연도별 평균 3행")
def d08(d: Draw) -> Draft:
    gu, y = d.gu(), d.year_number(last=2023)
    p = years(y, y + 2)
    every_year = " AND ".join(f"count(*) FILTER (WHERE {year(k).has()}) >= 10" for k in range(y, y + 3))
    apt = d.apt(gu, p, having=every_year)
    where = (is_apt(apt.seq), p.has())
    return Draft(
        f"{gu} {apt.dong} '{apt.called}' 단지의 평균 거래금액을 {p} 해마다 한 행씩 알려 주세요. 단위는 만원이고 정수로 "
        "반올림해 주세요.",
        select(f'{YEAR} AS "연도", {MEAN} AS "평균 거래금액(만원)"', *where, tail=BY_FIRST),
        (LABEL, real(0)),
        row_count=3,
        rules=(LIVE_ONLY, FIND_APT),
        base=smallest_group(YEAR, *where),
    ).trap_cancelled()


@template("D09", "월평균 건수. 건수를 열두 달로 나눈다")
def d09(d: Draw) -> Draft:
    gu, p = d.gu(), d.year()
    where = (in_gu(gu), p.has())
    return Draft(
        f"{p}에 {gu}에서는 한 달에 평균 몇 건의 아파트 매매가 있었나요? 소수 첫째 자리까지 반올림해 주세요.",
        select('count(*) / 12.0 AS "월평균 거래 건수"', *where),
        (real(1),),
        rules=(LIVE_ONLY,),
        base=count(*where),
    ).trap_cancelled()


@template("D10", "월별로 센 뒤 조건에 맞는 달을 다시 센다")
def d10(d: Draw) -> Draft:
    gu, n = d.gu(), d.pick((100, 150, 200, 300))
    per_month = select("t.deal_ym, count(*) AS n", in_gu(gu), FULL_YEARS.has(), tail="GROUP BY t.deal_ym")
    return Draft(
        f"2020년 1월부터 2025년 12월까지 {gu}에서 한 달 아파트 매매가 {n}건을 넘은 달은 몇 달인가요?",
        with_step("per_month", per_month, f'SELECT count(*) AS "달의 수"\nFROM per_month\nWHERE n > {n}'),
        (INT,),
        rules=(LIVE_ONLY,),
        needs=(
            (
                "넘지 않은 달도 있음",
                with_step("per_month", per_month, f"SELECT count(*) FROM per_month WHERE n <= {n}"),
            ),
        ),
    ).trap_cancelled()


@template("D11", "상반기와 하반기의 평균 견주기")
def d11(d: Draw) -> Draft:
    gu, y = d.gu(), d.year_number()
    first, second = half(y, 1), half(y, 2)
    means = select(
        f"{MEAN} FILTER (WHERE {first.has()}) AS first_half,\n"
        f"       {MEAN} FILTER (WHERE {second.has()}) AS second_half",
        in_gu(gu),
    )
    return (
        Draft(
            f"{y}년 {gu}의 하반기 아파트 평균 거래금액은 상반기보다 몇 퍼센트 높거나 낮은가요? 낮으면 음수로, 소수 첫째 "
            "자리까지 반올림해 주세요.",
            with_step(
                "means", means, 'SELECT 100.0 * (second_half - first_half) / first_half AS "증감률(%)"\nFROM means'
            ),
            (real(1),),
            rules=(LIVE_ONLY,),
            base=smallest_group(f"t.deal_date >= DATE '{second.start}'", in_gu(gu), year(y).has()),
        )
        .trap("상반기가 아니라 하반기 값으로 나눔", "/ first_half", "/ second_half")
        .trap_cancelled()
    )


@template("D12", "1년 전 같은 달과 견주기")
def d12(d: Draw) -> Draft:
    gu, (y, m) = d.gu(), d.month_number(first=(2021, 1))
    before, after = month(y - 1, m), month(y, m)
    difference = f"count(*) FILTER (WHERE {after.has()})\n       - count(*) FILTER (WHERE {before.has()})"
    return Draft(
        f"{after} {gu}의 아파트 매매는 1년 전 같은 달보다 몇 건 많거나 적었나요? 적었으면 음수로 적어 주세요.",
        select(f'{difference} AS "건수 차이"', in_gu(gu)),
        (INT,),
        rules=(LIVE_ONLY,),
        needs=(("두 달의 건수가 다름", select(difference, in_gu(gu))),),
    ).trap_cancelled()


@template("D13", "조건을 처음 만족한 달 찾기")
def d13(d: Draw) -> Draft:
    gu, n = d.gu(), d.pick((30, 50, 70, 100))
    per_month = select("t.deal_ym, count(*) AS n", in_gu(gu), tail="GROUP BY t.deal_ym")
    return Draft(
        f"2020년 1월부터 볼 때 {gu}의 한 달 아파트 매매가 처음으로 {n}건 아래로 떨어진 계약월은 언제인가요? 202001처럼 "
        "여섯 자리로 적어 주세요.",
        with_step("per_month", per_month, f'SELECT min(deal_ym) AS "계약월"\nFROM per_month\nWHERE n < {n}'),
        (TEXT,),
        rules=(LIVE_ONLY,),
        # 처음부터 적었던 구에서는 '떨어졌다'고 물을 수 없다.
        needs=(
            (
                "첫 석 달은 그 건수 이상",
                with_step(
                    "per_month",
                    per_month,
                    "SELECT CASE WHEN count(*) = 3 THEN 1 ELSE 0 END FROM per_month "
                    f"WHERE deal_ym <= '202003' AND n >= {n}",
                ),
            ),
        ),
    ).trap_sql(
        "처음 떨어진 달이 아니라 건수가 가장 적은 달을 답함",
        with_step("per_month", per_month, 'SELECT deal_ym AS "계약월"\nFROM per_month\nORDER BY n, deal_ym\nLIMIT 1'),
    )


@template("D14", "누적 건수 12행")
def d14(d: Draw) -> Draft:
    gu, p = d.gu(), d.year()
    return Draft(
        f"{p} {gu}의 아파트 매매 누적 건수를 1월부터 12월까지 달마다 한 행씩 알려 주세요. 누적 건수는 1월부터 그달까지 "
        "더한 건수입니다.",
        select(
            't.deal_ym AS "계약월", sum(count(*)) OVER (ORDER BY t.deal_ym) AS "누적 거래 건수"',
            in_gu(gu),
            p.has(),
            tail=BY_MONTH,
        ),
        (LABEL, INT),
        row_count=12,
        rules=(LIVE_ONLY,),
    ).trap_cancelled()
