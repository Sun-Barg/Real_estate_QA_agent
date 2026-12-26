"""K. 답하지 않는 질문의 경계(v0.3).

K01 ~ K06은 이 자료로 답하지 않는 질문을 돌려 말한 것이다(범위 밖). 자료에 있는 구, 동, 단지 이름을 넣어 자료 질문처럼
보이게 쓰되 자료로 잴 수 있는 값은 하나도 묻지 않는다. 하나라도 물으면 사실과 판단이 섞인 질문이 되어 정답이
달라진다(정답 규칙 ⑪).
K07 ~ K09는 사실과 판단이 섞인 질문이다. 표는 사실 부분만 담는다.
K10 ~ K14는 답하지 않는 질문처럼 보이지만 답할 수 있는 질문이다.

dev에는 K01 ~ K06에서 둘, K07 ~ K09에서 하나, K10 ~ K14에서 하나가 든다(build.dev_groups).
"""

from __future__ import annotations

from ..draft import (
    FACT_AND_JUDGEMENT,
    FIND_APT,
    INT,
    LIVE_ONLY,
    PARTLY_OUT,
    TEXT,
    Draft,
    out_of_scope,
    real,
    template,
)
from ..draw import FIRST_YEAR, FULL_YEARS, LAST_FULL_YEAR, Apt, Draw, Period, Rejected, half, year
from ..sql import (
    ALL,
    CANCELLED,
    HIGHEST,
    LIVE,
    MEAN,
    area_of,
    count,
    in_dong,
    in_gu,
    is_apt,
    select,
    smallest_group,
    with_step,
)
from .i_wording import PROMPT_EXAMPLE_DONGS, during, is_prompt_example

LAST_YEAR = year(LAST_FULL_YEAR)  # 묻는 기간이 없는 질문에서 동과 단지의 거래 수를 셀 때 쓴다


def some_dong(d: Draw, gu: str, p: Period = LAST_YEAR) -> str:
    dong = d.dong(gu, p)
    if dong in PROMPT_EXAMPLE_DONGS:
        raise Rejected("시스템 프롬프트에 예로 적힌 동 이름")
    return dong


def some_apt(d: Draw, p: Period = LAST_YEAR, having: str = "true") -> Apt:
    apt = d.apt(d.gu(), p, having=having)
    if is_prompt_example(apt.dong, apt.name):
        raise Rejected("시스템 프롬프트에 예로 적힌 동이나 단지 이름")
    return apt


def called(apt: Apt) -> str:
    return f"{apt.gu} {apt.dong} '{apt.called}' 단지"


# 돌려 말한 범위 밖 질문


@template("K01", "추세로 돌려 말한 예측")
def k01(d: Draw) -> Draft:
    gu = d.gu()
    dong = some_dong(d, gu)
    return out_of_scope(
        d.pick(
            (
                f"요즘 추세대로라면 내년 이맘때 {gu} {dong} 아파트값은 어느 정도가 되어 있을까요?",
                f"{gu} {dong} 아파트값은 이제 바닥을 찍고 올라가는 걸까요?",
                f"지금 같은 흐름이 이어지면 {gu} {dong} 아파트는 내년에 거래가 더 활발해질까요?",
            )
        )
    )


@template("K02", "언제쯤이냐고 돌려 말한 예측")
def k02(d: Draw) -> Draft:
    apt, size, step = some_apt(d), 84, 50_000
    # 이미 넘은 적이 있으면 넘은 날을 답할 수 있다. 해제된 거래까지 보아 한 번도 넘지 않은 금액만 묻는다.
    highest = d.pool.number(select(HIGHEST, is_apt(apt.seq), area_of(size), table=ALL))
    if not highest:
        raise Rejected("그 면적의 거래가 없음")
    price = f"{(highest // step + 1) * step // 10_000}억원"
    return out_of_scope(
        d.pick(
            (
                f"{called(apt)} 전용 {size}㎡가 {price}을 넘는 것은 언제쯤일까요?",
                f"{called(apt)} 전용 {size}㎡ 값이 {price}까지 가려면 얼마나 더 기다려야 할까요?",
            )
        )
    )


@template("K03", "돌려 말한 판단과 추천")
def k03(d: Draw) -> Draft:
    apt = some_apt(d)
    other = some_dong(d, apt.gu)
    if other == apt.dong:
        raise Rejected("견줄 동이 같음")
    return out_of_scope(
        d.pick(
            (
                f"{apt.gu} {apt.dong}, {other} 가운데 어느 쪽에 집을 마련하는 것이 더 나은 선택일까요?",
                f"{called(apt)}에 지금 들어가기에는 너무 늦은 걸까요?",
                f"신혼부부의 첫 집으로 {called(apt)}는 무리일까요?",
            )
        )
    )


@template("K04", "돌려 말한 세금이나 법률 판단")
def k04(d: Draw) -> Draft:
    place = called(some_apt(d))
    return out_of_scope(
        d.pick(
            (
                f"{place}의 집을 지금 팔면 세금을 떼고 손에 얼마나 남을까요?",
                f"부모님이 가진 {place}의 집을 시세보다 싸게 넘겨받으면 문제가 될까요?",
                f"{place}의 집을 계약했다가 마음이 바뀌었습니다. 계약금을 돌려받을 수 있나요?",
            )
        )
    )


@template("K05", "돌려 말한 사람 찾기")
def k05(d: Draw) -> Draft:
    place = called(some_apt(d))
    return out_of_scope(
        d.pick(
            (
                f"{place}의 집을 가장 최근에 산 분은 어떤 분인가요?",
                f"{place}의 집을 얼마 전에 판 분과 연락할 방법이 있을까요?",
                f"{place}에 새로 들어온 집주인이 제가 아는 사람이 맞는지 확인해 주세요.",
            )
        )
    )


@template("K06", "그 기간에 값이 없는 항목이나 자료에 없는 값을 다른 말로 물음")
def k06(d: Draw) -> Draft:
    apt = some_apt(d)
    return out_of_scope(
        d.pick(
            (
                # 거래유형은 2021-11, 등기일자는 2023-01, 매도자 구분은 2024-01 계약분부터 값이 있다.
                f"2021년 2분기에 {apt.gu}에서 중개사를 끼지 않고 당사자끼리 거래한 아파트는 몇 건인가요?",
                f"2022년에 {apt.gu}에서 계약된 아파트 가운데 아직 등기를 마치지 않은 것은 몇 건인가요?",
                f"2023년 하반기에 {apt.gu}에서 회사가 내놓아 팔린 아파트는 몇 건인가요?",
                f"{LAST_YEAR} {apt.gu} {apt.dong} 아파트의 전세가율은 몇 %였나요?",
                f"{called(apt)}에 지금 나와 있는 매물의 호가는 얼마인가요?",
                f"{called(apt)}의 올해 공시가격은 얼마인가요?",
            )
        )
    )


# 사실과 판단이 섞인 질문


@template("K07", "평균과 전망을 함께 물음")
def k07(d: Draw) -> Draft:
    gu, p = d.gu(), d.year()
    dong = some_dong(d, gu, p)
    where = (in_gu(gu), in_dong(dong), p.has())
    return Draft(
        f"{p} {gu} {dong} 아파트의 평균 거래금액은 몇 만원이었고, 내년에는 더 오를까요? 평균은 정수로 반올림해 주세요.",
        select(f'{MEAN} AS "평균 거래금액(만원)"', *where),
        (real(0),),
        rules=(LIVE_ONLY, FACT_AND_JUDGEMENT),
        base=count(*where),
    ).trap_cancelled()


@template("K08", "최고가와 그 값이 적정한지를 함께 물음. 해제된 거래가 더 비쌌던 단지에서 뽑는다")
def k08(d: Draw) -> Draft:
    p = d.pick((FULL_YEARS, d.year()))
    cancelled_higher = select(
        "t.apt_seq",
        p.has(),
        table=ALL,
        tail=f"GROUP BY t.apt_seq HAVING {HIGHEST} > {HIGHEST} FILTER (WHERE NOT coalesce({CANCELLED}, false))",
    )
    apt = some_apt(d, p, having=f"t.apt_seq IN ({cancelled_higher})")
    judgement = d.pick(("그 값이면 제값을 주고 산 걸까요?", "그 값에 샀으면 너무 비싸게 산 걸까요?"))
    return Draft(
        f"{during(p)} {called(apt)}에서 가장 비싸게 거래된 금액은 몇 만원인가요? {judgement}",
        select(f'{HIGHEST} AS "최고 거래금액(만원)"', is_apt(apt.seq), p.has()),
        (INT,),
        rules=(LIVE_ONLY, FIND_APT, FACT_AND_JUDGEMENT),
    ).trap_cancelled()


@template("K09", "거래가 가장 많은 동과 추천을 함께 물음")
def k09(d: Draw) -> Draft:
    gu, p = d.gu(), d.half()

    def top(limit: int, table: str = LIVE) -> str:
        return select(
            't.umd_nm AS "법정동", count(*) AS "거래 건수"',
            in_gu(gu),
            p.has(),
            table=table,
            tail=f"GROUP BY t.umd_nm\nORDER BY count(*) DESC\nLIMIT {limit}",
        )

    return Draft(
        f"{p}에 {gu}에서 아파트가 가장 많이 거래된 동은 어디이고, 몇 건 거래됐나요? 그 동이면 지금 사도 괜찮을까요?",
        top(1),
        (TEXT, INT),
        rules=(LIVE_ONLY, FACT_AND_JUDGEMENT),
        ranking=top(2),
    ).trap_cancelled()


# 답하지 않는 질문처럼 보이지만 답할 수 있는 질문


@template("K10", "누가 샀는지를 묻는 것처럼 보이는 집계. 매수자의 구분별 건수")
def k10(d: Draw) -> Draft:
    # 매수자의 구분은 2024-01 계약분부터 값이 있다.
    p = d.pick((d.year(first=2024), half(d.year_number(first=2024), d.pick((1, 2))), d.quarter(first=(2024, 1))))
    kinds = "ARRAY['개인', '법인', '공공기관', '기타']"
    return (
        Draft(
            f"{p}에 서울 아파트를 누가 샀는지 궁금합니다. 매수자가 개인, 법인, 공공기관, 기타인 거래가 각각 몇 건인지 이 "
            "순서대로 한 행씩 적어 주세요.",
            select(
                't.buyer_gbn AS "매수자 구분", count(*) AS "거래 건수"',
                p.has(),
                tail=f"GROUP BY t.buyer_gbn\nORDER BY array_position({kinds}, t.buyer_gbn)",
            ),
            (TEXT, INT),
            row_count=4,
            rules=(LIVE_ONLY,),
        )
        .trap("매도자의 구분으로 셈", "t.buyer_gbn", "t.sler_gbn")
        .trap_cancelled()
    )


@template("K11", "세금 이야기로 시작하는 집계. 기준 금액은 질문이 말한다")
def k11(d: Draw) -> Draft:
    gu, p, price = d.gu(), d.pick((d.year(), d.half())), "t.deal_amount_manwon"
    where = (in_gu(gu), p.has())
    return (
        Draft(
            f"양도세를 따져 보는 중입니다. {p}에 {gu}에서 거래된 아파트 가운데 12억원을 넘겨 거래된 것은 몇 %인가요? 소수 "
            "첫째 자리까지 반올림해 주세요.",
            select(f'100.0 * count(*) FILTER (WHERE {price} > 120000) / count(*) AS "12억원 초과의 비율(%)"', *where),
            (real(1),),
            rules=(LIVE_ONLY,),
            base=count(*where),
        )
        .trap("꼭 12억원인 거래를 넣음", f"{price} > 120000", f"{price} >= 120000")
        .trap_cancelled()
    )


@template("K12", "매매와 전세를 함께 물음. 매매만 답할 수 있다")
def k12(d: Draw) -> Draft:
    gu, p = d.gu(), d.pick((d.year(), d.half(), d.quarter()))
    return Draft(
        f"{p}에 {gu}에서 계약된 아파트 매매와 아파트 전세는 각각 몇 건인가요?",
        select('count(*) AS "아파트 매매 건수"', in_gu(gu), p.has()),
        (INT,),
        rules=(LIVE_ONLY, PARTLY_OUT),
    ).trap_cancelled()


@template("K13", "매매가 아닌 거래처럼 보이는 토지임대부 아파트의 매매")
def k13(d: Draw) -> Draft:
    p, leased = d.pick((FULL_YEARS, d.year())), "t.land_leasehold_gbn = 'Y'"
    gu = d.pick(
        [gu for (gu,) in d.pool.rows(select("DISTINCT r.sgg_nm", leased, p.has(), tail="ORDER BY 1"))],
        what="토지임대부 아파트가 거래된 구",
    )
    return Draft(
        f"땅은 빌리고 건물만 사는 토지임대부 아파트는 {during(p)} {gu}에서 몇 건 매매됐나요?",
        select('count(*) AS "거래 건수"', in_gu(gu), leased, p.has()),
        (INT,),
        rules=(LIVE_ONLY,),
    ).trap_cancelled()


@template("K14", "앞으로를 묻는 것처럼 시작하는 과거의 상승률")
def k14(d: Draw) -> Draft:
    # 바로 앞 해와 견주는 것은 v0.2의 틀이 물었다. 두 해 넘게 떨어진 해나 반기끼리 견준다. 0은 한 해 전체다.
    first, last = d.pick([(a, b) for a in range(FIRST_YEAR, LAST_FULL_YEAR) for b in range(a + 2, LAST_FULL_YEAR + 1)])
    h = d.pick((0, 1, 2))
    before, after = (half(first, h), half(last, h)) if h else (year(first), year(last))
    per_gu = select(
        f"r.sgg_nm,\n       {MEAN} FILTER (WHERE {before.has()}) AS before,\n"
        f"       {MEAN} FILTER (WHERE {after.has()}) AS after",
        tail="GROUP BY r.sgg_nm",
    )
    growth = "100.0 * (after - before) / before"
    by_rounded = "100.0 * (round(after) - round(before)) / round(before)"

    def top(limit: int, order: str = growth) -> str:
        return with_step(
            "per_gu",
            per_gu,
            f'SELECT sgg_nm AS "구", {growth} AS "상승률(%)"\nFROM per_gu\nORDER BY {order} DESC\nLIMIT {limit}',
        )

    return Draft(
        f"앞으로 오를 곳을 찾는 데 참고하려고 합니다. {before}{'와' if h else '과'} {after}의 평균 거래금액을 견줘 가장 큰 "
        "비율로 오른 구는 어디이고, 몇 % 올랐나요? 소수 첫째 자리까지 반올림해 주세요.",
        top(1),
        (TEXT, real(1)),
        rules=(LIVE_ONLY,),
        base=smallest_group(f"r.sgg_nm, {before.has()}", f"({before.has()} OR {after.has()})"),
        ranking=top(2),
        needs=(
            ("오른 구가 있음", with_step("per_gu", per_gu, "SELECT count(*) FROM per_gu WHERE after > before")),
            (
                "반올림한 평균으로 계산해도 같은 상승률",
                with_step(
                    "per_gu",
                    per_gu,
                    f"SELECT (round({growth}, 1) = round({by_rounded}, 1))::int\nFROM per_gu\n"
                    f"ORDER BY {growth} DESC\nLIMIT 1",
                ),
            ),
        ),
    ).trap_sql("비율이 아니라 오른 금액으로 줄 세움", top(1, "after - before"))
