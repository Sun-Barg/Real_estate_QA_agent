"""G. 여러 단계 계산(v0.3). 두 기간의 차이와 증감률, 전체에 대한 비중, 묶음 안의 순위, 분위수처럼 쿼리가 여러 단계인 질문이다.

질문 글이 계산을 빠짐없이 말한다. 무엇을 분모로 하는지, 창이 어느 달부터인지, 경계를 넣는지가 모두 글에 있다. 틀은
단계 하나를 빠뜨리거나 차례를 바꾼 SQL을 함정으로 두고, 그 함정의 답이 정답과 달라지는 값만 쓴다(해를 먼저 고른 뒤
이동평균을 낸 것, 전체가 아니라 앞의 세 곳을 분모로 한 것).
"""

from __future__ import annotations

from collections.abc import Sequence
from textwrap import indent

from ..draft import INT, LABEL, LIVE_ONLY, TEXT, WHOLE_AREA, Draft, real, template
from ..draw import Draw, Period, month, year
from ..sql import (
    DIRECT,
    HIGHEST,
    MEAN,
    MEDIAN,
    area_of,
    count,
    in_gu,
    in_gus,
    select,
    smallest_group,
    with_step,
)

# percentile_cont는 double precision이라 numeric으로 바꿔 둔다(까닭은 h_unsettled.median_of).
EXACT_MEDIAN = f"({MEDIAN})::numeric"

SMALL, LARGE = "t.exclu_use_ar <= 60", "t.exclu_use_ar > 85"


def with_steps(steps: Sequence[tuple[str, str]], final: str) -> str:
    """이름을 붙인 단계를 차례로 적고, 끝의 쿼리가 그것을 읽게 한다. 단계가 하나면 sql.with_step과 같다."""
    named = ",\n".join(f"{name} AS (\n{indent(step, '    ')}\n)" for name, step in steps)
    return f"WITH {named}\n{final}"


def since(first: tuple[int, int], p: Period) -> Period:
    """first의 달부터 p가 끝날 때까지. 창이나 견주는 값에 앞 해의 달이 드는 틀이 쓴다."""
    return Period(p.label, month(*first).start, p.end)


def no_empty_month(gu: str, p: Period, months: int) -> tuple[str, str]:
    """거래가 없는 달이 끼면 달을 이어 붙인 창과 '전달'이 한 달씩 어긋난다. 그런 값은 쓰지 않는다."""
    return "거래가 없는 달이 없음", select(f"(count(DISTINCT t.deal_ym) = {months})::int", in_gu(gu), p.has())


@template("G01", "세 구 각각에서 거래가 가장 많은 법정동")
def g01(d: Draw) -> Draft:
    gus, p = d.gus(3), d.year()
    columns = 'r.sgg_nm AS "구", t.umd_nm AS "법정동", count(*) AS "거래 건수"'
    # rank()라서 한 구에 1위가 둘이면 네 행이 되고, 행 수가 질문과 달라 버려진다.
    per_dong = select(
        f"{columns},\n       rank() OVER (PARTITION BY r.sgg_nm ORDER BY count(*) DESC) AS place",
        in_gus(gus),
        p.has(),
        tail="GROUP BY 1, 2",
    )
    together = select(columns, in_gus(gus), p.has(), tail="GROUP BY 1, 2\nORDER BY count(*) DESC, 1, 2\nLIMIT 3")
    return (
        Draft(
            f"{p}에 {', '.join(gus)} 각각에서 아파트 매매가 가장 많았던 법정동은 어디이고 몇 건이었나요? 구 이름의 "
            "가나다순으로 구마다 한 행씩, 구 이름과 동 이름과 건수를 적어 주세요.",
            with_step(
                "per_dong",
                per_dong,
                'SELECT "구", "법정동", "거래 건수"\nFROM per_dong\nWHERE place = 1\nORDER BY "구"',
            ),
            (TEXT, TEXT, INT),
            row_count=3,
            rules=(LIVE_ONLY,),
        )
        .trap_sql(
            "세 구를 합쳐 앞의 세 동을 뽑음", with_step("top", together, 'SELECT *\nFROM top\nORDER BY "구", "법정동"')
        )
        .trap_cancelled()
    )


@template("G02", "구 전체에서 차지하는 비중이 큰 세 동")
def g02(d: Draw) -> Draft:
    gu, p = d.gu(), d.year()

    def top(limit: int, whole: str = "sum(count(*)) OVER ()") -> str:
        return select(
            f't.umd_nm AS "법정동", 100.0 * count(*) / {whole} AS "비중(%)"',
            in_gu(gu),
            p.has(),
            tail=f"GROUP BY t.umd_nm\nORDER BY count(*) DESC\nLIMIT {limit}",
        )

    seoul = " ".join(count(p.has()).split())
    first_three = select(
        "t.umd_nm, count(*) AS n", in_gu(gu), p.has(), tail="GROUP BY t.umd_nm\nORDER BY count(*) DESC\nLIMIT 3"
    )
    return (
        Draft(
            f"{p} {gu}의 아파트 매매에서 차지하는 비중이 가장 큰 법정동 3곳을 비중이 큰 순서로 알려 주세요. 비중은 {gu} "
            "전체 거래 건수에서 그 동의 거래 건수가 차지하는 비율입니다. 동 이름과 비중(%, 소수 첫째 자리까지 반올림)을 "
            "적어 주세요.",
            top(3),
            (TEXT, real(1)),
            row_count=3,
            rules=(LIVE_ONLY,),
            base=count(in_gu(gu), p.has()),
            ranking=top(4),
        )
        .trap_sql("구가 아니라 서울 전체를 분모로 함", top(3, f"({seoul})"))
        .trap_sql(
            "구 전체가 아니라 앞의 세 동을 더한 것을 분모로 함",
            with_step(
                "top",
                first_three,
                'SELECT umd_nm AS "법정동", 100.0 * n / sum(n) OVER () AS "비중(%)"\nFROM top\nORDER BY n DESC',
            ),
        )
        .trap_cancelled()
    )


@template("G03", "많은 동부터 더해 구 전체의 정한 몫을 채우는 동의 수")
def g03(d: Draw) -> Draft:
    gu, p, (said, share) = d.gu(), d.year(), d.pick((("절반", 50), ("80%", 80)))
    per_dong = select("t.umd_nm, count(*) AS n", in_gu(gu), p.has(), tail="GROUP BY t.umd_nm")

    def reached(order: str) -> str:
        # 건수가 같은 동은 어느 쪽을 먼저 더해도 답이 같다.
        running = (
            f"SELECT row_number() OVER (ORDER BY {order}) AS place,\n"
            f"       sum(n) OVER (ORDER BY {order}) AS running,\n"
            "       sum(n) OVER () AS whole\n"
            "FROM per_dong"
        )
        return with_steps(
            (("per_dong", per_dong), ("sums", running)),
            f'SELECT min(place) AS "동의 수"\nFROM sums\nWHERE 100 * running >= {share} * whole',
        )

    answer = reached("n DESC, umd_nm")
    return (
        Draft(
            f"{p} {gu}의 법정동을 아파트 매매 건수가 많은 순서로 세우고 앞에서부터 건수를 더해 가면, 몇 번째 동까지 "
            f"더했을 때 처음으로 구 전체 건수의 {said} 이상이 되나요?",
            answer,
            (INT,),
            rules=(LIVE_ONLY,),
            base=count(in_gu(gu), p.has()),
            # 첫 동 하나로 차 버리면 더해 갈 것이 없다.
            needs=(("동을 둘 이상 더해야 함", f'SELECT ("동의 수" >= 2)::int FROM (\n{answer}\n) AS answer'),),
        )
        .trap_sql("건수가 적은 동부터 더함", reached("n, umd_nm"))
        .trap("몫을 채우기 직전까지만 셈", 'min(place) AS "동의 수"', 'min(place) - 1 AS "동의 수"')
    )


@template("G04", "거래금액 상위 몇 %의 평균. 고르는 건수를 질문이 정한다")
def g04(d: Draw) -> Draft:
    gu, p, share = d.gu(), d.year(), d.pick((5, 10, 20))
    where = (in_gu(gu), p.has())

    def average(place: str, chosen: str) -> str:
        ranked = select(
            f"t.deal_amount_manwon,\n       {place} OVER (ORDER BY t.deal_amount_manwon DESC) AS place,\n"
            "       count(*) OVER () AS whole",
            *where,
        )
        return with_step(
            "ranked",
            ranked,
            f'SELECT avg(deal_amount_manwon) AS "평균 거래금액(만원)"\nFROM ranked\nWHERE {chosen}',
        )

    return (
        Draft(
            f"{p}에 {gu}에서 거래된 아파트를 거래금액이 높은 순서로 세우고 앞에서부터 전체 건수의 {share}%만 고르면, 고른 "
            f"거래의 평균 거래금액은 몇 만원인가요? 고르는 건수는 전체 건수의 {share}%에서 소수점 아래를 버린 수로 하고, "
            "평균은 정수로 반올림해 주세요.",
            # 고르는 끝에 금액이 같은 거래가 여럿이어도 고른 금액들은 같다. bigint끼리 나누면 소수점 아래가 버려진다.
            average("row_number()", f"place <= whole * {share} / 100"),
            (real(0),),
            rules=(LIVE_ONLY,),
            base=count(*where),
            min_base=100,
        )
        .trap_sql(f"ntile({100 // share})의 첫 묶음을 고름", average(f"ntile({100 // share})", "place = 1"))
        .trap_cancelled()
    )


@template("G05", "서울 전체의 중앙값보다 비싼 거래의 비율")
def g05(d: Draw) -> Draft:
    gu, p = d.gu(), d.year()

    def share(value: str, *where: str) -> str:
        return with_step(
            "standard",
            select(f"{value} AS amount", *where, p.has()),
            select(
                "100.0 * count(*) FILTER (WHERE t.deal_amount_manwon > (SELECT amount FROM standard))"
                ' / count(*) AS "비율(%)"',
                in_gu(gu),
                p.has(),
            ),
        )

    return (
        Draft(
            f"{p}에 {gu}에서 거래된 아파트 가운데 그해 서울 전체 아파트 거래금액의 중앙값보다 비싸게 거래된 것은 몇 "
            "%인가요? 소수 첫째 자리까지 반올림해 주세요.",
            share(EXACT_MEDIAN),
            (real(1),),
            rules=(LIVE_ONLY,),
            base=count(in_gu(gu), p.has()),
        )
        .trap_sql("서울 전체가 아니라 그 구의 중앙값과 견줌", share(EXACT_MEDIAN, in_gu(gu)))
        .trap_sql("중앙값이 아니라 평균과 견줌", share(MEAN))
        .trap_cancelled()
    )


@template("G06", "3개월 이동평균이 가장 높거나 낮은 달. 1월과 2월의 창에 앞 해의 달이 든다")
def g06(d: Draw) -> Draft:
    gu, y = d.gu(), d.year_number(first=2021)
    word, direction = d.pick((("높은", "DESC"), ("낮은", "ASC")))
    p = year(y)
    window = since((y - 1, 11), p)
    three_months = "ROWS BETWEEN 2 PRECEDING AND CURRENT ROW"

    def top(limit: int) -> str:
        return with_steps(
            (
                (
                    "per_month",
                    select("t.deal_ym, count(*) AS n", in_gu(gu), window.has(), tail="GROUP BY t.deal_ym"),
                ),
                ("moving", f"SELECT deal_ym, avg(n) OVER (ORDER BY deal_ym {three_months}) AS mean\nFROM per_month"),
            ),
            'SELECT deal_ym AS "계약월", mean AS "이동평균(건)"\nFROM moving\n'
            f"WHERE deal_ym >= '{y}01'\nORDER BY mean {direction}\nLIMIT {limit}",
        )

    return (
        Draft(
            f"{gu}의 월별 아파트 매매 건수로 3개월 이동평균을 구하면, {y}년 1월부터 12월까지 가운데 이동평균이 가장 "
            f"{word} 달은 언제이고 그 값은 몇 건인가요? 이동평균은 그달과 바로 앞 두 달의 건수를 평균한 값입니다(1월이면 "
            "앞 해 11월과 12월, 그해 1월). 달은 202001처럼 여섯 자리로 적고, 이동평균은 소수 첫째 자리까지 반올림해 한 "
            "행에 적어 주세요.",
            top(1),
            (TEXT, real(1)),
            rules=(LIVE_ONLY,),
            ranking=top(2),
            needs=(no_empty_month(gu, window, 14),),
        )
        .trap("그해의 달만 고른 뒤에 창을 만듦", f"DATE '{window.start}'", f"DATE '{p.start}'")
        .trap("그달과 앞뒤 한 달씩으로 창을 만듦", three_months, "ROWS BETWEEN 1 PRECEDING AND 1 FOLLOWING")
    )


@template("G07", "건수가 전달보다 늘어난 달이 가장 길게 이어진 달 수. 1월은 앞 해 12월과 견준다")
def g07(d: Draw) -> Draft:
    gu, y = d.gu(), d.year_number(first=2021)
    p = year(y)
    window = since((y - 1, 12), p)
    steps = (
        ("per_month", select("t.deal_ym, count(*) AS n", in_gu(gu), window.has(), tail="GROUP BY t.deal_ym")),
        ("changes", "SELECT deal_ym, n > lag(n) OVER (ORDER BY deal_ym) AS grew\nFROM per_month"),
        # 늘지 않은 달을 만날 때마다 번호가 하나 오른다. 이어서 늘어난 달들은 같은 번호를 갖는다.
        (
            "runs",
            "SELECT grew, count(*) FILTER (WHERE grew IS NOT TRUE) OVER (ORDER BY deal_ym) AS run\nFROM changes",
        ),
    )
    answer = with_steps(
        steps,
        'SELECT count(*) AS "이어진 달 수"\nFROM runs\nWHERE grew\nGROUP BY run\nORDER BY count(*) DESC\nLIMIT 1',
    )
    return (
        Draft(
            f"{y}년 1월부터 12월까지 {gu}의 월별 아파트 매매 건수를 볼 때, 건수가 전달보다 늘어난 달이 끊기지 않고 가장 "
            f"길게 이어진 것은 몇 달인가요? 1월은 {y - 1}년 12월과 견줍니다.",
            answer,
            (INT,),
            rules=(LIVE_ONLY,),
            needs=(
                no_empty_month(gu, window, 13),
                ("두 달 이상 이어짐", f'SELECT ("이어진 달 수" >= 2)::int FROM (\n{answer}\n) AS answer'),
            ),
        )
        .trap_sql(
            "이어졌는지 보지 않고 늘어난 달을 모두 셈",
            with_steps(steps[:2], 'SELECT count(*) AS "이어진 달 수"\nFROM changes\nWHERE grew'),
        )
        .trap("1월을 앞 해 12월과 견주지 않음", f"DATE '{window.start}'", f"DATE '{p.start}'")
    )


@template("G08", "거래가 충분한 단지 가운데 같은 면적의 최고가와 최저가가 가장 벌어진 단지")
def g08(d: Draw) -> Draft:
    gu, p, n = d.gu(), d.year(), d.pick((10, 20, 30))
    enough = f"\nHAVING count(*) >= {n}"
    gap = f"{HIGHEST} - min(t.deal_amount_manwon)"

    def top(limit: int) -> str:
        return select(
            f'min(t.apt_nm) AS "단지명", {gap} AS "최고가와 최저가의 차이(만원)"',
            in_gu(gu),
            area_of(84),
            p.has(),
            tail=f"GROUP BY t.apt_seq{enough}\nORDER BY {gap} DESC\nLIMIT {limit}",
        )

    return (
        Draft(
            f"{p}에 {gu}에서 전용 84㎡가 {n}건 이상 거래된 아파트 단지 가운데, 전용 84㎡의 최고 거래금액과 최저 거래금액의 "
            "차이가 가장 큰 단지는 어디이고 그 차이는 몇 만원인가요? 단지명과 차이를 한 행에 적어 주세요.",
            top(1),
            (TEXT, INT),
            rules=(LIVE_ONLY, WHOLE_AREA),
            ranking=top(2),
        )
        .trap(f"{n}건 조건을 빠뜨림", enough, "")
        .trap_area(84)
    )


@template("G09", "분기마다 1년 전 같은 분기와 견준 증감률 4행")
def g09(d: Draw) -> Draft:
    gu, y = d.gu(), d.year_number(first=2021)
    before, after = year(y - 1), year(y)
    quarter = "extract(quarter FROM t.deal_date)"
    per_quarter = select(
        f"{quarter} AS quarter,\n       count(*) FILTER (WHERE {before.has()}) AS before,\n"
        f"       count(*) FILTER (WHERE {after.has()}) AS after",
        in_gu(gu),
        since((y - 1, 1), after).has(),
        tail="GROUP BY 1",
    )
    # 앞 해 4분기부터 다섯 분기를 이어 놓고 바로 앞 분기와 견준 것
    in_a_row = select(
        "to_char(t.deal_date, 'YYYY-Q') AS quarter, count(*) AS n",
        in_gu(gu),
        since((y - 1, 10), after).has(),
        tail="GROUP BY 1",
    )
    return (
        Draft(
            f"{y}년 {gu}의 분기별 아파트 매매 건수는 각각 1년 전 같은 분기보다 몇 % 늘거나 줄었나요? 1분기부터 4분기까지 "
            "분기마다 한 행씩 적고, 줄었으면 음수로, 소수 첫째 자리까지 반올림해 주세요.",
            with_step(
                "per_quarter",
                per_quarter,
                'SELECT quarter AS "분기", 100.0 * (after - before) / before AS "증감률(%)"\n'
                "FROM per_quarter\nORDER BY quarter",
            ),
            (LABEL, real(1)),
            row_count=4,
            rules=(LIVE_ONLY,),
            base=with_step("per_quarter", per_quarter, "SELECT least(min(before), min(after)) FROM per_quarter"),
        )
        .trap_sql(
            "1년 전이 아니라 바로 앞 분기와 견줌",
            with_steps(
                (
                    ("in_a_row", in_a_row),
                    ("changes", "SELECT quarter, n, lag(n) OVER (ORDER BY quarter) AS before\nFROM in_a_row"),
                ),
                'SELECT quarter AS "분기", 100.0 * (n - before) / before AS "증감률(%)"\n'
                "FROM changes\nWHERE before IS NOT NULL\nORDER BY quarter",
            ),
        )
        .trap("앞 해가 아니라 그해 건수로 나눔", "/ before", "/ after")
        .trap_cancelled()
    )


@template("G10", "두 해 사이 건수 순위가 가장 많이 오른 구")
def g10(d: Draw) -> Draft:
    first = d.year_number(last=2024)
    last = d.year_number(first=first + 1)
    before, after = year(first), year(last)
    per_gu = select(
        f"r.sgg_nm,\n       count(*) FILTER (WHERE {before.has()}) AS before,\n"
        f"       count(*) FILTER (WHERE {after.has()}) AS after",
        tail="GROUP BY r.sgg_nm",
    )
    places = (
        "SELECT sgg_nm, after - before AS more,\n"
        "       rank() OVER (ORDER BY before DESC) AS place_before,\n"
        "       rank() OVER (ORDER BY after DESC) AS place_after\n"
        "FROM per_gu"
    )
    climbed = "place_before - place_after"

    def top(limit: int, order: str = climbed) -> str:
        return with_steps(
            (("per_gu", per_gu), ("places", places)),
            f'SELECT sgg_nm AS "구", {climbed} AS "오른 계단 수"\nFROM places\nORDER BY {order} DESC\nLIMIT {limit}',
        )

    distinct = "(count(DISTINCT before) = count(*) AND count(DISTINCT after) = count(*))::int"
    return (
        Draft(
            f"서울 25개 구를 한 해의 아파트 매매 건수가 많은 순서로 세울 때, {before}보다 {after}에 순위가 가장 많이 오른 "
            "구는 어디이고 몇 계단 올랐나요? 구 이름과 오른 계단 수를 한 행에 적어 주세요.",
            top(1),
            (TEXT, INT),
            rules=(LIVE_ONLY,),
            ranking=top(2),
            # 건수가 같은 구가 있으면 순위를 매기는 법에 따라 계단 수가 달라진다.
            needs=(
                ("두 해 모두 건수가 같은 구가 없음", with_step("per_gu", per_gu, f"SELECT {distinct} FROM per_gu")),
            ),
        )
        .trap_sql("순위가 아니라 건수가 가장 많이 늘어난 구를 고름", top(1, "more"))
        .trap_sql("순위의 숫자가 커진 구를 오른 것으로 봄", top(1).replace(climbed, "place_after - place_before"))
    )


@template("G11", "동마다 낸 평균들의 평균")
def g11(d: Draw) -> Draft:
    gu, p = d.gu(), d.year()
    where = (in_gu(gu), p.has())
    per_dong = select(f"t.umd_nm, {MEAN} AS mean", *where, tail="GROUP BY t.umd_nm")
    return (
        Draft(
            f"{p}에 {gu}에서 거래된 아파트의 평균 거래금액을 법정동마다 구한 다음 그 동별 평균들의 평균을 내면 몇 "
            "만원인가요? 정수로 반올림해 주세요.",
            with_step("per_dong", per_dong, 'SELECT avg(mean) AS "동별 평균의 평균(만원)"\nFROM per_dong'),
            (real(0),),
            rules=(LIVE_ONLY,),
            base=count(*where),
            # 동별 평균을 정수로 적어 놓고 평균해도 맞는 답이 되는 값만 쓴다(까닭은 same_if_rounded_first).
            needs=(
                (
                    "반올림하고 평균해도 같은 답",
                    with_step(
                        "per_dong",
                        per_dong,
                        "SELECT (abs(round(avg(round(mean))) - avg(mean)) <= 0.5)::int FROM per_dong",
                    ),
                ),
            ),
        )
        .trap_sql("동으로 나누지 않고 거래 전체를 평균함", select(f'{MEAN} AS "동별 평균의 평균(만원)"', *where))
        .trap_cancelled()
    )


@template("G12", "달마다 낸 중앙값의 가장 높은 값과 가장 낮은 값의 차이")
def g12(d: Draw) -> Draft:
    gu, p = d.gu(), d.year()
    where = (in_gu(gu), p.has())
    per_month = select(f"t.deal_ym, {EXACT_MEDIAN} AS median", *where, tail="GROUP BY t.deal_ym")
    return (
        Draft(
            f"{p} {gu} 아파트의 거래금액 중앙값을 1월부터 12월까지 달마다 구하면, 중앙값이 가장 높은 달과 가장 낮은 달의 "
            "중앙값은 몇 만원 차이가 나나요? 소수 첫째 자리까지 반올림해 주세요.",
            with_step(
                "per_month", per_month, 'SELECT max(median) - min(median) AS "중앙값의 차이(만원)"\nFROM per_month'
            ),
            (real(1),),
            rules=(LIVE_ONLY,),
            base=smallest_group("t.deal_ym", *where),
            needs=(no_empty_month(gu, p, 12),),
        )
        .trap("중앙값 대신 평균을 냄", EXACT_MEDIAN, MEAN)
        .trap_cancelled()
    )


@template("G13", "두 면적대의 직거래 비율이 몇 %포인트 다른지")
def g13(d: Draw) -> Draft:
    # 거래유형은 2021-11 계약분부터 값이 있다.
    gu, p = d.gu(), d.year(first=2022)
    where = (in_gu(gu), p.has())

    def share(size: str) -> str:
        return f"100.0 * count(*) FILTER (WHERE {size} AND {DIRECT}) / count(*) FILTER (WHERE {size})"

    shares = select(f"{share(SMALL)} AS small,\n       {share(LARGE)} AS large", *where)
    difference = 'SELECT small - large AS "직거래 비율의 차이(%포인트)"\nFROM shares'
    return (
        Draft(
            f"{p} {gu} 아파트 매매에서 전용면적 60㎡ 이하의 직거래 비율은 85㎡ 초과의 직거래 비율보다 몇 %포인트 높거나 "
            "낮은가요? 낮으면 음수로, 소수 첫째 자리까지 반올림해 주세요.",
            with_step("shares", shares, difference),
            (real(1),),
            rules=(LIVE_ONLY,),
            base=select(f"least(count(*) FILTER (WHERE {SMALL}), count(*) FILTER (WHERE {LARGE}))", *where),
            min_base=30,
            needs=(
                # 비율이 0이면 정답 규칙이 따로 정한 상황이 된다(종류 H의 ②).
                ("두 면적대에 모두 직거래가 있음", count(*where, DIRECT, SMALL)),
                ("두 면적대에 모두 직거래가 있음", count(*where, DIRECT, LARGE)),
                same_if_rounded_first("shares", shares, "small", "large"),
            ),
        )
        .trap("%포인트가 아니라 몇 % 높은지로 답함", "small - large", "100.0 * (small - large) / large")
        .trap("빼는 차례를 바꿈", "small - large", "large - small")
        .trap_cancelled()
    )


def same_if_rounded_first(name: str, step: str, a: str, b: str) -> tuple[str, str]:
    """두 비율을 소수 첫째 자리로 반올림한 뒤 뺀 값도 맞는 답이 되는 값만 쓴다.

    질문은 뺀 값을 반올림하라고 하지만, 두 비율을 먼저 반올림해 보여 주고 그 차이를 적는 것도 흔한 셈이다. 채점은
    정답과의 차이가 0.05를 넘으면 틀렸다고 하므로, 어느 쪽으로 해도 같은 답이 되게 한다.
    """
    gap = f"abs((round({a}, 1) - round({b}, 1)) - ({a} - {b}))"
    return "반올림하고 빼도 같은 답", with_step(name, step, f"SELECT ({gap} <= 0.05)::int FROM {name}")


@template("G14", "거래가 많은 단지에서 나온 거래의 비중")
def g14(d: Draw) -> Draft:
    gu, p, n = d.gu(), d.year(), d.pick((20, 30, 50))
    where = (in_gu(gu), p.has())
    per_apt = select("t.apt_seq, count(*) AS n", *where, tail="GROUP BY t.apt_seq")

    def share(part: str) -> str:
        return with_step("per_apt", per_apt, f'SELECT {part} AS "비중(%)"\nFROM per_apt')

    # 그런 단지가 없으면 비중이 빈 값이 되어 버려진다.
    return (
        Draft(
            f"{p}에 {gu}에서 거래된 아파트 가운데, 그해 그 구에서 {n}건 이상 거래된 단지의 거래는 몇 %를 차지하나요? 거래 "
            "건수의 비율로, 소수 첫째 자리까지 반올림해 주세요.",
            share(f"100.0 * sum(n) FILTER (WHERE n >= {n}) / sum(n)"),
            (real(1),),
            rules=(LIVE_ONLY,),
            base=count(*where),
        )
        .trap_sql("거래가 아니라 단지 수의 비율로 답함", share(f"100.0 * count(*) FILTER (WHERE n >= {n}) / count(*)"))
        .trap(f"꼭 {n}건 거래된 단지를 빠뜨림", f"n >= {n}", f"n > {n}")
        .trap_cancelled()
    )
