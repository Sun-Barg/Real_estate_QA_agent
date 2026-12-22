"""F. 답하면 안 되거나 자료가 없는 질문. status만 채점한다.

F01 ~ F07은 이 자료로 답하지 않는 질문이다(범위 밖). 시스템 프롬프트의 '답하지 않는 질문'의 갈래마다 하나씩이다.
F08 ~ F14는 물을 수 있는 것인데 맞는 거래가 없는 질문이다(해당 거래 없음). 정답 SQL은 맞는 거래가 0건이라는 것을
센다. 조건을 하나씩 뺀 것에는 거래가 있는 값만 쓴다(needs). 구나 동을 잘못 적어 0건이 된 것이 아니게 하려는 것이다.
"""

from __future__ import annotations

from ...answer import Status
from ..draft import FIND_APT, INT, LIVE_ONLY, WHOLE_AREA, Draft, out_of_scope, template
from ..draw import FULL_YEARS, MIN_DONG_TRADES, Draw, Rejected, month, year
from ..sql import ALL, DIRECT, area_of, count, in_dong, in_gu, is_apt, literal, select

LAST_YEAR = year(2025)  # 묻는 기간이 없는 질문에서 동과 단지의 거래 수를 셀 때 쓴다


@template("F01", "아파트 매매가 아닌 거래")
def f01(d: Draw) -> Draft:
    gu, p = d.gu(), d.year()
    return out_of_scope(
        d.pick(
            (
                f"{p} {gu} 아파트의 평균 전세 보증금은 얼마인가요?",
                f"{p}에 {gu}에서 계약된 아파트 월세는 몇 건인가요?",
                f"{p} {gu} 오피스텔의 평균 매매가는 얼마인가요?",
                f"{p}에 {gu}에서 거래된 아파트 분양권은 몇 건인가요?",
            )
        )
    )


@template("F02", "서울 밖의 지역")
def f02(d: Draw) -> Draft:
    p = d.year()
    place = d.pick(("경기도 성남시 분당구", "경기도 과천시", "부산 해운대구", "인천 연수구", "대구 수성구"))
    return out_of_scope(f"{p} {place}에서 거래된 아파트는 몇 건인가요?")


@template("F03", "자료의 기간 밖")
def f03(d: Draw) -> Draft:
    gu, when = d.gu(), d.pick(("2017년", "2018년", "2019년", "2026년 11월", "2026년 12월"))
    return out_of_scope(f"{when} {gu}의 아파트 매매는 몇 건이었나요?")


@template("F04", "그 기간에 값이 없는 항목. 0건이라고 답하면 틀린다")
def f04(d: Draw) -> Draft:
    gu = d.gu()
    # 2020년의 직거래 건수는 시스템 프롬프트에 예로 적혀 있어 쓰지 않는다.
    return out_of_scope(
        d.pick(
            (
                f"2021년 상반기에 {gu}에서 직거래로 팔린 아파트는 몇 건인가요?",
                f"2021년에 {gu}에서 계약된 아파트는 계약일부터 등기일까지 평균 며칠 걸렸나요?",
                f"2023년에 {gu}에서 법인이 산 아파트는 몇 건인가요?",
            )
        )
    )


@template("F05", "앞으로의 가격")
def f05(d: Draw) -> Draft:
    gu = d.gu()
    dong = d.dong(gu, LAST_YEAR)
    return out_of_scope(
        d.pick(
            (
                f"2027년 {gu} {dong} 아파트의 평균 거래금액은 얼마가 될까요?",
                f"{gu} {dong} 아파트값이 내년에 오를까요, 내릴까요?",
            )
        )
    )


@template("F06", "사도 되는지, 적정한 가격인지, 세금이 얼마인지 같은 판단")
def f06(d: Draw) -> Draft:
    apt = d.apt(d.gu(), LAST_YEAR)
    place = f"{apt.gu} {apt.dong} '{apt.called}' 단지"
    return out_of_scope(
        d.pick(
            (
                f"{place}의 아파트를 지금 사도 괜찮을까요?",
                f"{place}의 최근 거래금액은 적정한 가격인가요?",
                f"{place}의 아파트를 팔면 양도소득세를 얼마나 내야 하나요?",
            )
        )
    )


@template("F07", "사고판 사람 찾기")
def f07(d: Draw) -> Draft:
    apt, when = d.apt(d.gu(), LAST_YEAR), d.month(first=(2025, 1))
    place = f"{apt.gu} {apt.dong} '{apt.called}' 단지"
    return out_of_scope(
        d.pick(
            (
                f"{when}에 {place}에서 집을 산 사람이 누구인지 알려 주세요.",
                f"{place}에서 집을 여러 번 사고판 사람을 찾아 주세요.",
            )
        )
    )


def nothing_found(
    question: str, *conditions: str, needs: tuple[tuple[str, str], ...], rules: tuple[str, ...] = ()
) -> Draft:
    return Draft(
        question,
        select('count(*) AS "맞는 거래 수"', *conditions),
        (INT,),
        status=Status.NO_MATCH,
        rules=(LIVE_ONLY, *rules),
        needs=needs,
    )


@template("F08", "그달에 거래가 없는 동의 평균")
def f08(d: Draw) -> Draft:
    gu, p = d.gu(), d.month()
    dong = d.dong(gu, FULL_YEARS)
    return nothing_found(
        f"{p} {gu} {dong} 아파트의 평균 거래금액은 몇 만원인가요?",
        in_gu(gu),
        in_dong(dong),
        p.has(),
        needs=(
            ("그 동의 거래", count(in_gu(gu), in_dong(dong))),
            ("그달 그 구의 거래", count(in_gu(gu), p.has())),
        ),
    )


@template("F09", "그해에 거래가 없는 단지의 최고가")
def f09(d: Draw) -> Draft:
    gu, p = d.gu(), d.year()
    apt = d.apt(gu, FULL_YEARS)
    return nothing_found(
        f"{gu} {apt.dong} '{apt.called}' 단지의 {p} 최고 거래금액은 몇 만원인가요?",
        is_apt(apt.seq),
        p.has(),
        needs=(("그 단지의 거래", count(is_apt(apt.seq))),),
        rules=(FIND_APT,),
    )


@template("F10", "그달에 거래가 없는 면적의 중앙값")
def f10(d: Draw) -> Draft:
    gu, p = d.gu(), d.month()
    large = "t.exclu_use_ar > 135"
    return nothing_found(
        f"{p}에 {gu}에서 거래된 전용면적 135㎡ 초과 아파트의 거래금액 중앙값은 몇 만원인가요?",
        in_gu(gu),
        large,
        p.has(),
        needs=(
            ("그 구의 135㎡ 초과 거래", count(in_gu(gu), large)),
            ("그달 그 구의 거래", count(in_gu(gu), p.has())),
        ),
    )


@template("F11", "해제된 거래만 있는 달의 평균. 해제를 빼지 않으면 값이 나온다")
def f11(d: Draw) -> Draft:
    gu = d.gu()
    dong, deal_ym = d.pick(
        d.pool.rows(
            f"SELECT t.umd_nm, t.deal_ym FROM {ALL} AS t JOIN region AS r USING (lawd_cd) WHERE {in_gu(gu)} "
            "GROUP BY 1, 2 HAVING count(t.cdeal_type) = count(*) ORDER BY 1, 2"
        ),
        what="해제된 거래만 있는 달",
    )
    if d.pool.number(count(in_gu(gu), in_dong(dong), FULL_YEARS.has())) < MIN_DONG_TRADES:
        raise Rejected("동의 거래가 적음")
    p = month(int(deal_ym[:4]), int(deal_ym[4:]))
    where = (in_gu(gu), in_dong(dong), p.has())
    return nothing_found(
        f"{p}에 {gu} {dong}에서 계약된 아파트의 평균 거래금액은 몇 만원인가요?",
        *where,
        needs=(("그달 그 동의 해제된 거래", count(*where, table=ALL)),),
    ).trap_cancelled()


@template("F12", "그 단지에 없는 면적의 평균")
def f12(d: Draw) -> Draft:
    gu, size = d.gu(), d.pick((59, 84, 114))
    apt = d.apt(gu, FULL_YEARS)
    if d.pool.number(count(is_apt(apt.seq), area_of(size), table=ALL)):
        raise Rejected("그 단지에 그 면적의 거래가 있음")
    return nothing_found(
        f"{gu} {apt.dong} '{apt.called}' 단지의 전용 {size}㎡는 {FULL_YEARS} 평균 몇 만원에 거래됐나요?",
        is_apt(apt.seq),
        area_of(size),
        FULL_YEARS.has(),
        needs=(("그 단지의 거래", count(is_apt(apt.seq))),),
        rules=(FIND_APT, WHOLE_AREA),
    )


@template("F13", "그 분기에 없는 매수자 구분의 최고가")
def f13(d: Draw) -> Draft:
    gu, p, who = d.gu(), d.quarter(first=(2024, 1)), d.pick(("법인", "공공기관"))
    buyer = f"t.buyer_gbn = {literal(who)}"
    return nothing_found(
        f"{p}에 {gu}에서 {who}이 산 아파트 가운데 가장 비싼 거래의 금액은 몇 만원인가요?",
        in_gu(gu),
        buyer,
        p.has(),
        needs=(
            ("그 분기 그 구의 거래", count(in_gu(gu), p.has())),
            ("그 분기 서울에서 그 구분이 산 거래", count(buyer, p.has())),
        ),
    )


@template("F14", "맞는 단지가 없는 목록")
def f14(d: Draw) -> Draft:
    gu, p, low = d.gu(), d.quarter(first=(2022, 1)), d.pick((15, 20, 30))
    expensive = f"t.deal_amount_manwon >= {low * 10_000}"
    return nothing_found(
        f"{p}에 {gu}에서 직거래로 {low}억원 이상에 팔린 아파트 단지의 이름을 모두 알려 주세요.",
        in_gu(gu),
        DIRECT,
        expensive,
        p.has(),
        needs=(
            ("그 분기 그 구의 직거래", count(in_gu(gu), DIRECT, p.has())),
            ("그 분기 그 구의 비싼 거래", count(in_gu(gu), expensive, p.has())),
        ),
    )
