"""B. 조건 조합: 면적, 층, 금액, 거래유형 같은 조건을 함께 건다."""

from __future__ import annotations

from ..draft import FIND_APT, INT, LIVE_ONLY, PYEONG, WHOLE_AREA, ZERO_IS_ANSWER, Draft, real, template
from ..draw import Draw
from ..sql import (
    DIRECT,
    HIGHEST,
    LIVE,
    MEAN,
    MEDIAN,
    area_of,
    count,
    in_dong,
    in_gu,
    is_apt,
    literal,
    select,
)


@template("B01", "'전용 84㎡'를 84 이상 85 미만으로 읽는다")
def b01(d: Draw) -> Draft:
    gu, p, size = d.gu(), d.year(), d.pick((49, 59, 84, 114))
    return (
        Draft(
            f"{p}에 {gu}에서 전용 {size}㎡ 아파트는 몇 건 거래됐나요?",
            select('count(*) AS "거래 건수"', in_gu(gu), area_of(size), p.has()),
            (INT,),
            rules=(LIVE_ONLY, WHOLE_AREA),
        )
        .trap_area(size)
        .trap_cancelled()
    )


@template("B02", "면적과 층. 이하와 이상")
def b02(d: Draw) -> Draft:
    gu, p, floor = d.gu(), d.year(), d.pick((10, 15, 20))
    return (
        Draft(
            f"{p}에 {gu}에서 전용면적이 60㎡ 이하이고 {floor}층 이상인 아파트는 몇 건 거래됐나요?",
            select('count(*) AS "거래 건수"', in_gu(gu), "t.exclu_use_ar <= 60", f"t.floor >= {floor}", p.has()),
            (INT,),
            rules=(LIVE_ONLY,),
        )
        .trap(f"{floor}층을 빠뜨림", f"t.floor >= {floor}", f"t.floor > {floor}")
        .trap_cancelled()
    )


@template("B03", "초과 조건과 평균. 반기의 경계")
def b03(d: Draw) -> Draft:
    gu, p = d.gu(), d.half()
    where = (in_gu(gu), "t.exclu_use_ar > 85", p.has())
    return Draft(
        f"{p}에 {gu}에서 거래된 전용면적 85㎡ 초과 아파트의 평균 거래금액은 몇 만원인가요? 정수로 반올림해 주세요.",
        select(f'{MEAN} AS "평균 거래금액(만원)"', *where),
        (real(0),),
        rules=(LIVE_ONLY,),
        base=count(*where),
    ).trap_cancelled()


@template("B04", "건축년도 조건과 중앙값")
def b04(d: Draw) -> Draft:
    gu, p, built = d.gu(), d.year(), d.pick((2000, 2005, 2010, 2015))
    where = (in_gu(gu), f"t.build_year >= {built}", p.has())
    return (
        Draft(
            f"{gu}에서 {p}에 거래된 아파트 가운데 {built}년 이후({built}년 포함)에 지어진 것만 보면 거래금액 중앙값은 "
            "몇 만원인가요? 정수로 반올림해 주세요.",
            select(f'{MEDIAN} AS "거래금액 중앙값(만원)"', *where),
            (real(0),),
            rules=(LIVE_ONLY,),
            base=count(*where),
        )
        .trap(f"{built}년에 지은 것을 빠뜨림", f"t.build_year >= {built}", f"t.build_year > {built}")
        .trap_cancelled()
    )


@template("B05", "거래유형. 2021-11 계약분부터 값이 있다")
def b05(d: Draw) -> Draft:
    gu, p = d.gu(), d.quarter(first=(2022, 1))
    return Draft(
        f"{p}에 {gu}에서 직거래로 팔린 아파트는 몇 건인가요?",
        select('count(*) AS "직거래 건수"', in_gu(gu), DIRECT, p.has()),
        (INT,),
        rules=(LIVE_ONLY,),
    ).trap_cancelled()


@template("B06", "매도자와 매수자의 구분. 값 둘. 2024-01 계약분부터 값이 있다")
def b06(d: Draw) -> Draft:
    p = d.year(first=2024)
    who, did, column, other = d.pick(
        (
            ("법인", "산", "t.buyer_gbn", "t.sler_gbn"),
            ("법인", "판", "t.sler_gbn", "t.buyer_gbn"),
            ("공공기관", "산", "t.buyer_gbn", "t.sler_gbn"),
        )
    )
    where = (f"{column} = {literal(who)}", p.has())
    return (
        Draft(
            f"{p}에 서울에서 {who}이 {did} 아파트는 몇 건이고, 평균 거래금액은 몇 만원인가요? 평균은 정수로 "
            "반올림하고, 두 값을 한 행에 적어 주세요.",
            select(f'count(*) AS "거래 건수",\n       {MEAN} AS "평균 거래금액(만원)"', *where),
            (INT, real(0)),
            rules=(LIVE_ONLY,),
            base=count(*where),
        )
        .trap("매수자와 매도자를 바꿈", column, other)
        .trap_cancelled()
    )


@template("B07", "억원 조건을 만원으로 바꾼다. 이상과 미만")
def b07(d: Draw) -> Draft:
    gu, p, (low, high) = d.gu(), d.year(), d.pick(((5, 10), (10, 15), (15, 20), (20, 30)))
    below = f"t.deal_amount_manwon < {high * 10_000}"
    return (
        Draft(
            f"{p} {gu}에서 거래금액이 {low}억원 이상 {high}억원 미만인 아파트 매매는 몇 건인가요?",
            select('count(*) AS "거래 건수"', in_gu(gu), f"t.deal_amount_manwon >= {low * 10_000}", below, p.has()),
            (INT,),
            rules=(LIVE_ONLY,),
        )
        .trap(f"{high}억원인 거래를 넣음", below, below.replace("<", "<="))
        .trap_cancelled()
    )


@template("B08", "동과 면적과 해, 조건 셋")
def b08(d: Draw) -> Draft:
    gu, p, size = d.gu(), d.year(), d.pick((59, 84))
    dong = d.dong(gu, p)
    where = (in_gu(gu), in_dong(dong), area_of(size), p.has())
    return (
        Draft(
            f"{p}에 {gu} {dong}에서 거래된 전용 {size}㎡ 아파트의 평균 거래금액은 몇 만원인가요? 정수로 반올림해 주세요.",
            select(f'{MEAN} AS "평균 거래금액(만원)"', *where),
            (real(0),),
            rules=(LIVE_ONLY, WHOLE_AREA),
            base=count(*where),
        )
        .trap_area(size)
        .trap_cancelled()
    )


@template("B09", "비율. 정수끼리 나누지 않는다")
def b09(d: Draw) -> Draft:
    gu, p = d.gu(), d.year()
    # '3층 이하'라고 쓰지 않는다. 지하(음수 층)를 넣는지에 따라 답이 갈린다.
    floors, condition = d.pick(
        (("1층", "t.floor = 1"), ("1층부터 3층까지의", "t.floor BETWEEN 1 AND 3"), ("20층 이상", "t.floor >= 20"))
    )
    where = (in_gu(gu), p.has())
    return Draft(
        f"{p} {gu} 아파트 매매 가운데 {floors} 거래는 몇 퍼센트인가요? 소수 첫째 자리까지 반올림해 주세요.",
        select(f'100.0 * count(*) FILTER (WHERE {condition}) / count(*) AS "비율(%)"', *where),
        (real(1),),
        rules=(LIVE_ONLY,),
        base=count(*where),
    ).trap_cancelled()


@template("B10", "면적의 구간과 층, 최고가")
def b10(d: Draw) -> Draft:
    gu, p, floor = d.gu(), d.year(), d.pick((15, 20, 25))
    return Draft(
        f"{p}에 {gu}에서 거래된 전용면적 60㎡ 초과 85㎡ 이하, {floor}층 이상 아파트의 최고 거래금액은 몇 만원인가요?",
        select(
            f'{HIGHEST} AS "최고 거래금액(만원)"',
            in_gu(gu),
            "t.exclu_use_ar > 60 AND t.exclu_use_ar <= 85",
            f"t.floor >= {floor}",
            p.has(),
        ),
        (INT,),
        rules=(LIVE_ONLY,),
    ).trap("층 조건을 빠뜨림", f"\n  AND t.floor >= {floor}", "")


@template("B11", "평을 전용면적으로 바꾼다")
def b11(d: Draw) -> Draft:
    gu, p, size = d.gu(), d.year(), d.pick((25, 30, 35, 40))
    return Draft(
        f"{p}에 {gu}에서 전용면적이 {size}평 이상인 아파트는 몇 건 거래됐나요?",
        select('count(*) AS "거래 건수"', in_gu(gu), f"t.exclu_use_ar / 3.3058 >= {size}", p.has()),
        (INT,),
        rules=(LIVE_ONLY, PYEONG),
    ).trap_cancelled()


@template("B12", "단지 안의 면적 하나")
def b12(d: Draw) -> Draft:
    gu, p = d.gu(), d.year()
    apt = d.apt(gu, p, having="count(DISTINCT floor(t.exclu_use_ar)) >= 2")
    sizes = d.pool.rows(
        f"SELECT floor(t.exclu_use_ar)::int FROM {LIVE} AS t WHERE {is_apt(apt.seq)} AND {p.has()} "
        "GROUP BY 1 ORDER BY 1"
    )
    size = d.pick([row[0] for row in sizes])
    where = (is_apt(apt.seq), area_of(size), p.has())
    return (
        Draft(
            f"{gu} {apt.dong} '{apt.called}' 단지의 전용 {size}㎡는 {p}에 평균 몇 만원에 거래됐나요? "
            "정수로 반올림해 주세요.",
            select(f'{MEAN} AS "평균 거래금액(만원)"', *where),
            (real(0),),
            rules=(LIVE_ONLY, FIND_APT, WHOLE_AREA),
            base=count(*where),
            min_base=5,
        )
        .trap_area(size)
        .trap_cancelled()
    )


# 두 곳 이상이면 보통 쉼표로 이어져 있지만, 2024-01 계약분까지는 빈칸으로만 이어진 것도 있다('서울 양천구 서울
# 영등포구'). 전체 376,512행에서 쉼표 20,253건, 빈칸 3,659건이다(2026-12-22). 쉼표로 나누지 않고 찾는다.
@template("B13", "여러 곳 적힌 중개사 소재지. 2021-11 계약분부터 값이 있다")
def b13(d: Draw) -> Draft:
    (gu, agent_gu), p = d.gus(2), d.year(first=2022)
    listed = f"t.estate_agent_sgg_nm LIKE '%서울 {agent_gu}%'"
    return Draft(
        f"{p} {gu} 아파트 매매 가운데 중개사 소재지에 서울 {agent_gu}가 들어 있는 거래는 몇 건인가요? "
        "소재지가 두 곳 이상 적힌 거래도 셉니다.",
        select('count(*) AS "거래 건수"', in_gu(gu), listed, p.has()),
        (INT,),
        rules=(LIVE_ONLY,),
    ).trap("소재지가 두 곳 이상인 거래를 빠뜨림", listed, f"t.estate_agent_sgg_nm = '서울 {agent_gu}'")


@template("B14", "0건이 정답인 건수. '해당 거래 없음'이 아니라 0으로 답한다")
def b14(d: Draw) -> Draft:
    gu, p = d.gu(), d.month(first=(2021, 11))
    large = "t.exclu_use_ar > 135"
    return Draft(
        f"{p}에 {gu}에서 직거래로 팔린 전용면적 135㎡ 초과 아파트는 몇 건인가요?",
        select('count(*) AS "거래 건수"', in_gu(gu), DIRECT, large, p.has()),
        (INT,),
        rules=(LIVE_ONLY, ZERO_IS_ANSWER),
        needs=(
            ("그달 그 구의 직거래", count(in_gu(gu), DIRECT, p.has())),
            ("그달 그 구의 135㎡ 초과", count(in_gu(gu), large, p.has())),
        ),
    )
