"""E. 해제와 등기: 해제여부, 해제사유발생일, 등기일자를 쓴다."""

from __future__ import annotations

from ..draft import INT, LABEL, TEXT, Draft, real, template
from ..draw import FULL_YEARS, Draw
from ..sql import ALL, CANCELLED, HIGHEST, YEAR, count, in_gu, select, smallest_group

# 해제된 거래가 전체에서 차지하는 비율. 분모에 해제된 거래도 든다.
CANCELLED_RATIO = f"100.0 * count(*) FILTER (WHERE {CANCELLED}) / count(*)"
ONLY_LIVE_BELOW = ("분모에서 해제된 거래를 뺌", "/ count(*)", "/ count(*) FILTER (WHERE t.cdeal_type IS NULL)")
BY_CANCELLED_DAY = "계약일이 아니라 해제사유발생일로 해를 고름"
REGISTERED = "t.rgst_date IS NOT NULL"


@template("E01", "해제된 거래만 센다")
def e01(d: Draw) -> Draft:
    gu, p = d.gu(), d.year()
    return Draft(
        f"{p}에 {gu}에서 계약된 아파트 매매 가운데 해제된 거래는 몇 건인가요?",
        select('count(*) AS "해제 건수"', in_gu(gu), CANCELLED, p.has(), table=ALL),
        (INT,),
    ).trap(BY_CANCELLED_DAY, "t.deal_date", "t.cdeal_day")


@template("E02", "해제 비율. 분모에 해제된 거래도 넣는다")
def e02(d: Draw) -> Draft:
    gu, p = d.gu(), d.year()
    where = (in_gu(gu), p.has())
    return Draft(
        f"{p} {gu} 아파트 매매에서 해제된 거래의 비율은 몇 퍼센트인가요? 해제된 거래까지 넣은 전체 거래에서 차지하는 "
        "비율이고, 소수 첫째 자리까지 반올림해 주세요.",
        select(f'{CANCELLED_RATIO} AS "해제 비율(%)"', *where, table=ALL),
        (real(1),),
        base=count(*where, table=ALL),
    ).trap(*ONLY_LIVE_BELOW)


@template("E03", "해제 비율로 구의 순위")
def e03(d: Draw) -> Draft:
    p = d.year()

    def top(limit: int) -> str:
        return select(
            f'r.sgg_nm AS "구", {CANCELLED_RATIO} AS "해제 비율(%)"',
            p.has(),
            table=ALL,
            tail=f"GROUP BY r.sgg_nm\nORDER BY {CANCELLED_RATIO} DESC\nLIMIT {limit}",
        )

    return Draft(
        f"{p} 아파트 매매의 해제 비율이 가장 높은 구 3곳을 높은 순서로 알려 주세요. 해제된 거래까지 넣은 전체 거래에서 "
        "해제된 거래가 차지하는 비율입니다. 구 이름과 비율(%, 소수 첫째 자리까지 반올림)을 적어 주세요.",
        top(3),
        (TEXT, real(1)),
        row_count=3,
        base=smallest_group("r.sgg_nm", p.has(), table=ALL),
        ranking=top(4),
    ).trap(*ONLY_LIVE_BELOW)


@template("E04", "계약부터 해제까지 걸린 날의 중앙값")
def e04(d: Draw) -> Draft:
    gu, p = d.gu(), d.year()
    where = (in_gu(gu), CANCELLED, p.has())
    days = "t.cdeal_day - t.deal_date"
    median = f"percentile_cont(0.5) WITHIN GROUP (ORDER BY {days})"
    return Draft(
        f"{p}에 {gu}에서 계약됐다가 해제된 거래는 계약일부터 해제사유발생일까지 며칠 걸렸나요? 중앙값을 소수 첫째 자리까지 "
        "반올림해 주세요.",
        select(f'{median} AS "걸린 날의 중앙값"', *where, table=ALL),
        (real(1),),
        base=count(*where, table=ALL),
    ).trap("중앙값 대신 평균을 냄", median, f"avg({days})")


@template("E05", "계약부터 등기까지 걸린 날의 평균. 등기일자가 빈 거래를 뺀다")
def e05(d: Draw) -> Draft:
    gu, p = d.gu(), d.year(first=2023)
    where = (in_gu(gu), REGISTERED, p.has())
    return Draft(
        f"{p}에 {gu}에서 계약된 아파트는 계약일부터 등기일까지 평균 며칠 걸렸나요? 등기일자가 있는 거래만으로 구하고, 소수 "
        "첫째 자리까지 반올림해 주세요.",
        select('avg(t.rgst_date - t.deal_date) AS "걸린 날의 평균"', *where),
        (real(1),),
        base=count(*where),
    )


@template("E06", "등기된 거래의 비율")
def e06(d: Draw) -> Draft:
    gu, p = d.gu(), d.quarter(first=(2025, 1))
    where = (in_gu(gu), p.has())
    return Draft(
        f"{p}에 {gu}에서 계약되고 해제되지 않은 아파트 매매 가운데 등기일자가 있는 거래는 몇 퍼센트인가요? 소수 첫째 "
        "자리까지 반올림해 주세요.",
        select('100.0 * count(t.rgst_date) / count(*) AS "등기된 비율(%)"', *where),
        (real(1),),
        base=count(*where),
        # 몇 달 지난 분기는 모두 등기된 구가 많다. 답이 딱 100%인 값은 쓰지 않는다.
        needs=(("등기일자가 없는 거래도 있음", count(*where, "t.rgst_date IS NULL")),),
    ).trap_cancelled()


# E07과 E08은 계약한 때의 앞쪽 끝을 질문에 적는다. 적지 않으면 자료에 없는 거래(2020년 전에 계약돼 그달에 해제된 것,
# 2023년 전에 계약돼 그달에 등기된 것)까지 물은 것이 되어 데이터 범위에 걸친다.
@template("E07", "계약일이 아니라 해제사유발생일로 고른다")
def e07(d: Draw) -> Draft:
    p = d.month(first=(2020, 6))
    cancelled_then = p.has("t.cdeal_day")
    return Draft(
        f"2020년 1월 이후에 계약된 서울 아파트 매매 가운데 해제사유발생일이 {p}인 거래는 몇 건인가요?",
        select('count(*) AS "해제 건수"', "t.deal_date >= DATE '2020-01-01'", CANCELLED, cancelled_then, table=ALL),
        (INT,),
    ).trap("해제사유발생일이 아니라 계약일로 달을 고름", cancelled_then, p.has())


@template("E08", "계약일이 아니라 등기일자로 고른다")
def e08(d: Draw) -> Draft:
    gu, p = d.gu(), d.month(first=(2023, 6))
    registered_then = p.has("t.rgst_date")
    return Draft(
        f"2023년 1월 이후에 계약된 {gu} 아파트 매매 가운데 등기일자가 {p}인 거래는 몇 건인가요?",
        select('count(*) AS "등기 건수"', in_gu(gu), "t.deal_date >= DATE '2023-01-01'", registered_then),
        (INT,),
    ).trap("등기일자가 아니라 계약일로 달을 고름", registered_then, p.has())


@template("E09", "연도별 해제 건수 6행")
def e09(d: Draw) -> Draft:
    gu = d.gu()
    return Draft(
        f"{gu}에서 {FULL_YEARS} 계약된 아파트 매매 가운데 해제된 건수를 계약 연도마다 한 행씩, 연도순으로 알려 주세요.",
        select(
            f'{YEAR} AS "계약 연도", count(*) AS "해제 건수"',
            in_gu(gu),
            CANCELLED,
            FULL_YEARS.has(),
            table=ALL,
            tail="GROUP BY 1\nORDER BY 1",
        ),
        (LABEL, INT),
        row_count=6,
    ).trap(BY_CANCELLED_DAY, "t.deal_date", "t.cdeal_day")


@template("E10", "거래유형별 해제 비율 2행")
def e10(d: Draw) -> Draft:
    p = d.year(first=2022)
    return Draft(
        f"{p} 서울 아파트 매매의 해제 비율을 중개거래, 직거래 순서로 한 행씩 알려 주세요. 거래유형마다 해제된 거래까지 넣은 "
        "전체에서 해제된 거래가 차지하는 비율이고, 거래유형과 비율(%, 소수 첫째 자리까지 반올림)을 적어 주세요.",
        select(
            f't.dealing_gbn AS "거래유형", {CANCELLED_RATIO} AS "해제 비율(%)"',
            p.has(),
            table=ALL,
            tail="GROUP BY t.dealing_gbn\nORDER BY t.dealing_gbn",
        ),
        (TEXT, real(1)),
        row_count=2,
        base=smallest_group("t.dealing_gbn", p.has(), table=ALL),
    ).trap(*ONLY_LIVE_BELOW)


@template("E11", "며칠 안에 해제됐는지. 경계의 날을 넣는다")
def e11(d: Draw) -> Draft:
    gu, p, n = d.gu(), d.year(), d.pick((7, 14, 30))
    within = f"t.cdeal_day - t.deal_date <= {n}"
    return Draft(
        f"{p}에 {gu}에서 계약된 아파트 매매 가운데 계약일부터 해제사유발생일까지 {n}일 이하였던 것은 몇 건인가요?",
        select('count(*) AS "해제 건수"', in_gu(gu), CANCELLED, within, p.has(), table=ALL),
        (INT,),
    ).trap(f"꼭 {n}일인 거래를 빠뜨림", within, within.replace("<=", "<"))


@template("E12", "해제를 넣은 건수와 뺀 건수를 한 번에")
def e12(d: Draw) -> Draft:
    gu, p = d.gu(), d.half()
    live = " FILTER (WHERE t.cdeal_type IS NULL)"
    return Draft(
        f"{p} {gu} 아파트 매매 건수는 해제된 거래를 넣으면 몇 건이고, 빼면 몇 건인가요? 두 값을 한 행에 적어 주세요.",
        select(
            f'count(*) AS "해제를 넣은 건수",\n       count(*){live} AS "해제를 뺀 건수"', in_gu(gu), p.has(), table=ALL
        ),
        (INT, INT),
    ).trap("두 칸에 모두 해제를 넣은 건수를 적음", live, "")


@template("E13", "해제된 거래의 최고가")
def e13(d: Draw) -> Draft:
    gu, p = d.gu(), d.year()
    return Draft(
        f"{p}에 {gu}에서 계약됐다가 해제된 거래 가운데 가장 높은 거래금액은 몇 만원인가요?",
        select(f'{HIGHEST} AS "최고 거래금액(만원)"', in_gu(gu), CANCELLED, p.has(), table=ALL),
        (INT,),
    ).trap("해제되지 않은 거래까지 넣음", f"\n  AND {CANCELLED}", "")


@template("E14", "등기까지 오래 걸린 거래의 비율. 경계의 날을 넣지 않는다")
def e14(d: Draw) -> Draft:
    gu, p, n = d.gu(), d.year(first=2023), d.pick((60, 90, 120))
    where = (in_gu(gu), REGISTERED, p.has())
    longer = f"t.rgst_date - t.deal_date > {n}"
    return Draft(
        f"{p}에 {gu}에서 계약된 아파트 매매 가운데 계약일부터 등기일까지 {n}일이 넘게 걸린 거래는 몇 퍼센트인가요? "
        "등기일자가 있는 거래만으로 구하고, 소수 첫째 자리까지 반올림해 주세요.",
        select(f'100.0 * count(*) FILTER (WHERE {longer}) / count(*) AS "비율(%)"', *where),
        (real(1),),
        base=count(*where),
    ).trap(f"꼭 {n}일인 거래를 넣음", longer, longer.replace(">", ">="))
