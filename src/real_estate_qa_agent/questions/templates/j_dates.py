"""J. 날짜와 기간(v0.3). 상대적인 말('작년 하반기', '최근 6개월'), 해를 넘는 기간, 요일과 계절, 두 날짜 사이의 날수,
기간의 일부에만 값이 있는 항목을 묻는다.

상대적인 말은 시스템 프롬프트가 정한 기준(2026년 10월)에서 하나로 정해지는 것만 쓴다. '지난달'과 '이번 달'은 기준이
10월 안인지 바로 뒤인지에 따라 다른 달이 되므로 쓰지 않는다. 겨울도 어느 해의 겨울인지가 갈려 쓰지 않는다.

날수는 날짜끼리 빼서 정수로 낸다. interval 값은 만들지 않는다.
"""

from __future__ import annotations

from ..draft import INT, LABEL, LIVE_ONLY, PARTLY_OUT, TEXT, WHOLE_AREA, Draft, real, rule, template
from ..draw import DATA_LAST, Draw, Period, half, month, quarter, year
from ..sql import ALL, CANCELLED, DIRECT, MEAN, MEDIAN, area_of, count, in_dong, in_gu, literal, select, with_step

RELATIVE = rule(
    "기준 달",
    "오늘 날짜가 주어지지 않으므로 '올해', '작년', '최근' 같은 말은 2026년 10월을 기준으로 읽는다(시스템 프롬프트).",
)
SEASONS = rule("계절", "봄은 3 ~ 5월, 여름은 6 ~ 8월, 가을은 9 ~ 11월로 읽는다(관용적인 읽는 법).")

# 기준 달은 자료의 마지막 계약월이다. '올해'는 그해 1월부터 그달까지다.
THIS_YEAR, THIS_MONTH = DATA_LAST
LAST_YEAR = THIS_YEAR - 1

# percentile_cont는 double precision이라 numeric으로 바꿔 둔다(까닭은 h_unsettled.median_of).
EXACT_MEDIAN = f"({MEDIAN})::numeric"

DAYS_TO_REGISTER = "t.rgst_date - t.deal_date"
DAYS_TO_CANCEL = "t.cdeal_day - t.deal_date"
REGISTERED = "t.rgst_date IS NOT NULL"


def months(label: str, first: tuple[int, int], last: tuple[int, int]) -> Period:
    """first의 달부터 last의 달까지."""
    return Period(label, month(*first).start, month(*last).end)


def how_many(p: Period) -> str:
    """그 기간의 건수를 내는 식."""
    return f"count(*) FILTER (WHERE {p.has()})"


# 상대적인 말


@template("J01", "지난 분기와 그 앞 분기의 건수 차이")
def j01(d: Draw) -> Draft:
    gu = d.gu()
    now = (THIS_MONTH + 2) // 3
    before, last, this = (quarter(THIS_YEAR, q) for q in (now - 2, now - 1, now))

    def difference(later: Period, earlier: Period) -> str:
        return select(f'{how_many(later)} - {how_many(earlier)} AS "건수의 차이"', in_gu(gu))

    return (
        Draft(
            f"{gu}의 아파트 매매 건수는 지난 분기에 그 앞 분기보다 몇 건 늘거나 줄었나요? 줄었으면 음수로 적어 주세요.",
            difference(last, before),
            (INT,),
            rules=(LIVE_ONLY, RELATIVE),
        )
        .trap_sql("아직 끝나지 않은 이번 분기를 지난 분기로 읽음", difference(this, last))
        .trap_sql("빼는 차례를 바꿈", difference(before, last))
        .trap_cancelled()
    )


@template("J02", "작년 하반기의 평균")
def j02(d: Draw) -> Draft:
    gu, p = d.gu(), half(LAST_YEAR, 2)
    dong = d.dong(gu, p)
    where = (in_gu(gu), in_dong(dong), p.has())
    return (
        Draft(
            f"작년 하반기에 {gu} {dong}에서 거래된 아파트의 평균 거래금액은 몇 만원인가요? 정수로 반올림해 주세요.",
            select(f'{MEAN} AS "평균 거래금액(만원)"', *where),
            (real(0),),
            rules=(LIVE_ONLY, RELATIVE),
            base=count(*where),
        )
        .trap("올해 하반기로 읽음", p.has(), half(THIS_YEAR, 2).has())
        .trap("재작년 하반기로 읽음", p.has(), half(LAST_YEAR - 1, 2).has())
    )


@template("J03", "최근 몇 개월의 중앙값. 기준 달을 넣어 센다")
def j03(d: Draw) -> Draft:
    gu, n = d.gu(), d.pick((3, 6, 9))

    def recent(first: int, last: int = THIS_MONTH) -> str:
        return months(f"최근 {n}개월", (THIS_YEAR, first), (THIS_YEAR, last)).has()

    # 기준 달에서 끝나는 n달
    first = THIS_MONTH - n + 1
    where = (in_gu(gu), area_of(84), recent(first))
    return (
        Draft(
            f"최근 {n}개월 동안 {gu}에서 거래된 전용 84㎡ 아파트의 거래금액 중앙값은 몇 만원인가요? 소수 첫째 자리까지 "
            "반올림해 주세요.",
            select(f'{EXACT_MEDIAN} AS "거래금액 중앙값(만원)"', *where),
            (real(1),),
            rules=(LIVE_ONLY, WHOLE_AREA, RELATIVE),
            base=count(*where),
        )
        .trap("한 달 앞에서 시작해 한 달을 더 넣음", recent(first), recent(first - 1))
        .trap("기준 달을 빼고 그 앞의 달까지 셈", recent(first), recent(first - 1, THIS_MONTH - 1))
        .trap_area(84)
    )


@template("J04", "올해 건수가 작년 같은 기간보다 몇 % 늘거나 줄었는지")
def j04(d: Draw) -> Draft:
    gu = d.gu()

    def so_far(y: int) -> Period:
        return months(f"{y}년", (y, 1), (y, THIS_MONTH))

    def change(after: Period, before: Period) -> str:
        counts = select(f"{how_many(before)} AS before,\n       {how_many(after)} AS after", in_gu(gu))
        return with_step("counts", counts, 'SELECT 100.0 * (after - before) / before AS "증감률(%)"\nFROM counts')

    this, last = so_far(THIS_YEAR), so_far(LAST_YEAR)
    return (
        Draft(
            f"올해 {gu}의 아파트 매매 건수는 작년 같은 기간보다 몇 % 늘거나 줄었나요? 줄었으면 음수로, 소수 첫째 자리까지 "
            "반올림해 주세요.",
            change(this, last),
            (real(1),),
            rules=(LIVE_ONLY, RELATIVE),
            base=count(in_gu(gu), last.has()),
        )
        .trap_sql("작년 전체와 견줌", change(this, year(LAST_YEAR)))
        .trap_sql("작년과 재작년을 견줌", change(last, so_far(LAST_YEAR - 1)))
        .trap_cancelled()
    )


# 요일, 계절, 해를 넘는 기간


@template("J05", "계약일이 토요일이나 일요일인 거래의 비율")
def j05(d: Draw) -> Draft:
    gu, p = d.gu(), d.year()
    weekend = "extract(isodow FROM t.deal_date) IN (6, 7)"
    return (
        Draft(
            f"{p}에 {gu}에서 계약된 아파트 매매 가운데 계약일이 토요일이나 일요일인 거래는 몇 %인가요? 소수 첫째 자리까지 "
            "반올림해 주세요.",
            select(f'100.0 * count(*) FILTER (WHERE {weekend}) / count(*) AS "비율(%)"', in_gu(gu), p.has()),
            (real(1),),
            rules=(LIVE_ONLY,),
            base=count(in_gu(gu), p.has()),
        )
        .trap("일요일이 0인 번호에서 6과 7을 고름", weekend, "extract(dow FROM t.deal_date) IN (6, 7)")
        .trap("일요일이 0인 번호에서 5와 6을 고름", weekend, "extract(dow FROM t.deal_date) IN (5, 6)")
        .trap_cancelled()
    )


@template("J06", "요일별 건수 7행. 월요일부터 적는다")
def j06(d: Draw) -> Draft:
    gu, p = d.gu(), d.half()
    return (
        Draft(
            f"{p} {gu}의 아파트 매매 건수를 계약일의 요일마다 한 행씩, 월요일부터 일요일까지 차례로 알려 주세요. 요일과 "
            "건수를 적어 주세요.",
            select(
                'extract(isodow FROM t.deal_date) AS "요일(월요일이 1)", count(*) AS "거래 건수"',
                in_gu(gu),
                p.has(),
                tail="GROUP BY 1\nORDER BY 1",
            ),
            (LABEL, INT),
            row_count=7,
            rules=(LIVE_ONLY,),
        )
        .trap("일요일부터 적음", "extract(isodow", "extract(dow")
        .trap_cancelled()
    )


@template("J07", "계절로 말한 기간의 건수와 평균")
def j07(d: Draw) -> Draft:
    gu, (season, first) = d.gu(), d.pick((("봄", 3), ("여름", 6), ("가을", 9)))
    # 2026년 가을은 11월이 자료에 없다.
    y = d.year_number(last=THIS_YEAR if first + 2 <= THIS_MONTH else LAST_YEAR)
    p = months(f"{y}년 {season}", (y, first), (y, first + 2))
    return (
        Draft(
            f"{p}에 {gu}에서 거래된 아파트는 몇 건이고, 평균 거래금액은 몇 만원인가요? 평균은 정수로 반올림하고, 두 값을 "
            "한 행에 적어 주세요.",
            select(f'count(*) AS "거래 건수",\n       {MEAN} AS "평균 거래금액(만원)"', in_gu(gu), p.has()),
            (INT, real(0)),
            rules=(LIVE_ONLY, SEASONS),
            base=count(in_gu(gu), p.has()),
        )
        .trap("계절 대신 달력의 분기로 읽음", p.has(), quarter(y, first // 3 + 1).has())
        .trap_cancelled()
    )


@template("J08", "해를 넘는 몇 달의 월별 건수")
def j08(d: Draw) -> Draft:
    gu, y = d.gu(), d.year_number()
    first, last = d.pick(((12, 2), (11, 2), (11, 3)))
    p = months(f"{y}년 {first}월부터 이듬해 {last}월까지", (y, first), (y + 1, last))
    month_number = "extract(month FROM t.deal_date)"
    return (
        Draft(
            f"{p} {gu}의 아파트 매매 건수를 달마다 한 행씩, 이른 달부터 차례로 알려 주세요. 달과 건수를 적어 주세요.",
            select(
                't.deal_ym AS "계약월", count(*) AS "거래 건수"',
                in_gu(gu),
                p.has(),
                tail="GROUP BY t.deal_ym\nORDER BY t.deal_ym",
            ),
            (LABEL, INT),
            row_count=13 - first + last,
            rules=(LIVE_ONLY,),
        )
        .trap_sql(
            f"이듬해가 아니라 {y}년의 1월 ~ {last}월로 읽음",
            select(
                't.deal_ym AS "계약월", count(*) AS "거래 건수"',
                in_gu(gu),
                year(y).has(),
                f"({month_number} >= {first} OR {month_number} <= {last})",
                tail=f"GROUP BY t.deal_ym\nORDER BY min({month_number}) < {first}, t.deal_ym",
            ),
        )
        .trap("해를 보지 않고 월의 숫자로 줄 세움", "ORDER BY t.deal_ym", "ORDER BY right(t.deal_ym, 2)")
        .trap_cancelled()
    )


# 두 날짜 사이


@template("J09", "계약부터 등기까지 걸린 날을 네 구간으로 나눈 건수")
def j09(d: Draw) -> Draft:
    # 등기일자는 2023년 계약분부터 있다. 2026년 하반기의 계약은 아직 등기되지 않은 것이 많아 쓰지 않는다.
    gu, p = d.gu(), d.pick((year(2023), year(2024), year(2025), half(2026, 1)))
    spans = select(f"{DAYS_TO_REGISTER} AS days", in_gu(gu), REGISTERED, p.has())
    counts = (
        "SELECT CASE\n"
        "           WHEN days <= 30 THEN '30일 이하'\n"
        "           WHEN days <= 60 THEN '31일 이상 60일 이하'\n"
        "           WHEN days <= 90 THEN '61일 이상 90일 이하'\n"
        "           ELSE '91일 이상'\n"
        '       END AS "걸린 날", count(*) AS "거래 건수"\n'
        "FROM spans\nGROUP BY 1\nORDER BY min(days)"
    )
    return (
        Draft(
            f"{p}에 {gu}에서 계약되고 등기까지 마친 아파트 매매를 계약일부터 등기일까지 걸린 날로 나누면 30일 이하, 31일 "
            "이상 60일 이하, 61일 이상 90일 이하, 91일 이상이 각각 몇 건인가요? 이 순서대로 한 행씩, 구간과 건수를 적어 "
            "주세요.",
            with_step("spans", spans, counts),
            (LABEL, INT),
            row_count=4,
            rules=(LIVE_ONLY,),
        )
        .trap("등기일자가 없는 거래를 마지막 구간에 넣음", f"\n      AND {REGISTERED}", "")
        .trap("딱 30일, 60일, 90일인 거래를 다음 구간에 넣음", "WHEN days <= ", "WHEN days < ")
    )


@template("J10", "계약한 달 안에 등기까지 마친 거래의 건수")
def j10(d: Draw) -> Draft:
    gu, p = d.gu(), d.year(first=2023)
    same_month = "to_char(t.rgst_date, 'YYYYMM') = t.deal_ym"
    return (
        Draft(
            f"{p}에 {gu}에서 계약된 아파트 매매 가운데 계약한 달이 끝나기 전에 등기까지 마친 거래는 몇 건인가요?",
            select('count(*) AS "거래 건수"', in_gu(gu), same_month, p.has()),
            (INT,),
            rules=(LIVE_ONLY,),
        )
        .trap("달이 끝나기 전이 아니라 30일 안에 등기된 것을 셈", same_month, f"{DAYS_TO_REGISTER} <= 30")
        .trap(
            "계약한 달이 아니라 계약한 해 안에 등기된 것을 셈",
            same_month,
            "extract(year FROM t.rgst_date) = extract(year FROM t.deal_date)",
        )
    )


@template("J11", "계약한 해를 넘겨 해제된 거래의 건수")
def j11(d: Draw) -> Draft:
    gu, y = d.gu(), d.year_number()
    p = year(y)
    later = f"t.cdeal_day >= DATE '{p.end}'"
    contracted = f"\n  AND {p.has()}"
    return (
        Draft(
            f"{p}에 {gu}에서 계약된 아파트 매매 가운데 해제사유발생일이 이듬해 이후인 거래는 몇 건인가요?",
            select('count(*) AS "해제 건수"', in_gu(gu), CANCELLED, later, p.has(), table=ALL),
            (INT,),
        )
        .trap("해를 넘긴 것만 고르지 않고 해제된 거래를 모두 셈", f"\n  AND {later}", "")
        .trap("계약한 해를 보지 않고 그 뒤에 해제된 거래를 모두 셈", contracted, "")
    )


@template("J12", "계약부터 해제까지 가장 오래 걸린 거래의 계약일과 날수")
def j12(d: Draw) -> Draft:
    gu, p = d.gu(), d.year()

    def longest(limit: int) -> str:
        return select(
            f'to_char(t.deal_date, \'YYYY-MM-DD\') AS "계약일", {DAYS_TO_CANCEL} AS "걸린 날"',
            in_gu(gu),
            CANCELLED,
            p.has(),
            table=ALL,
            tail=f"ORDER BY {DAYS_TO_CANCEL} DESC\nLIMIT {limit}",
        )

    return (
        Draft(
            f"{p}에 {gu}에서 계약됐다가 해제된 아파트 매매 가운데 계약일부터 해제사유발생일까지 가장 오래 걸린 거래는 계약일이 "
            "언제이고 며칠 걸렸나요? 계약일은 2020-01-01처럼 적고, 계약일과 날수를 한 행에 적어 주세요.",
            longest(1),
            (TEXT, INT),
            ranking=longest(2),
        )
        .trap(
            "가장 늦게 해제된 거래를 고름", f"ORDER BY {DAYS_TO_CANCEL} DESC", "ORDER BY t.cdeal_day DESC, t.deal_date"
        )
        .trap("계약일이 아니라 해제사유발생일을 적음", "to_char(t.deal_date,", "to_char(t.cdeal_day,")
    )


# 기간의 일부에만 값이 있는 항목. 답할 수 있는 부분(값이 있는 달)만으로 낸 비율이 정답이다. 건수로 물으면 값이 없는
# 거래가 조건에 걸리지 않아 어느 쪽으로 세도 같으므로 비율로만 묻는다.


@template("J13", "거래유형이 기간의 뒤쪽에만 있는 직거래 비율")
def j13(d: Draw) -> Draft:
    gu, p = d.gu(), d.pick((year(2021), half(2021, 2), quarter(2021, 4)))
    known = Period(p.label, month(2021, 11).start, p.end)
    return (
        Draft(
            f"{p}에 {gu}에서 거래된 아파트 가운데 직거래는 몇 %인가요? 소수 첫째 자리까지 반올림해 주세요.",
            select(f'100.0 * count(*) FILTER (WHERE {DIRECT}) / count(*) AS "직거래 비율(%)"', in_gu(gu), known.has()),
            (real(1),),
            rules=(LIVE_ONLY, PARTLY_OUT),
            base=count(in_gu(gu), known.has()),
            min_base=30,
        )
        .trap("거래유형이 없는 달의 거래도 분모에 넣음", known.has(), p.has())
        .trap_cancelled()
    )


@template("J14", "매도자와 매수자의 구분이 기간의 뒤쪽에만 있는 법인 비율")
def j14(d: Draw) -> Draft:
    gu = d.gu()
    who, column = d.pick((("매도자", "t.sler_gbn"), ("매수자", "t.buyer_gbn")))
    first, last = d.pick((((2023, 7), (2024, 6)), ((2023, 1), (2024, 12)), ((2023, 10), (2024, 9))))
    p = months(f"{first[0]}년 {first[1]}월부터 {last[0]}년 {last[1]}월까지", first, last)
    known = Period(p.label, month(2024, 1).start, p.end)
    company = f"{column} = {literal('법인')}"
    return Draft(
        f"{p} {gu}에서 거래된 아파트 가운데 {who}가 법인인 거래는 몇 %인가요? 소수 첫째 자리까지 반올림해 주세요.",
        select(f'100.0 * count(*) FILTER (WHERE {company}) / count(*) AS "비율(%)"', in_gu(gu), known.has()),
        (real(1),),
        rules=(LIVE_ONLY, PARTLY_OUT),
        base=count(in_gu(gu), known.has()),
        min_base=100,
    ).trap(f"{who} 구분이 없는 달의 거래도 분모에 넣음", known.has(), p.has())
