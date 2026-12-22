"""A. 단순 집계: 조건이 지역과 기간뿐인 값 하나(A06만 둘)."""

from __future__ import annotations

from ..draft import FIND_APT, INT, LIVE_ONLY, Draft, real, template
from ..draw import FULL_YEARS, Draw, Rejected, years
from ..sql import HIGHEST, MEAN, MEDIAN, PRICE_PER_M2, count, in_dong, in_gu, is_apt, select


@template("A01", "구 하나와 한 해의 건수")
def a01(d: Draw) -> Draft:
    gu, p = d.gu(), d.year()
    if (gu, p.label) == ("강남구", "2024년"):
        raise Rejected("시스템 프롬프트에 예로 적힌 값")
    return Draft(
        f"{gu}에서 {p}에 계약된 아파트 매매는 모두 몇 건인가요?",
        select('count(*) AS "거래 건수"', in_gu(gu), p.has()),
        (INT,),
        rules=(LIVE_ONLY,),
    ).trap_cancelled()


@template("A02", "서울 전체의 한 달. 월의 경계")
def a02(d: Draw) -> Draft:
    p = d.month()
    return Draft(
        f"{p}에 서울 전체에서 계약된 아파트 매매는 몇 건인가요?",
        select('count(*) AS "거래 건수"', p.has()),
        (INT,),
        rules=(LIVE_ONLY,),
    ).trap_cancelled()


@template("A03", "평균과 반올림")
def a03(d: Draw) -> Draft:
    gu, p = d.gu(), d.year()
    where = (in_gu(gu), p.has())
    return Draft(
        f"{p} {gu} 아파트의 평균 거래금액은 몇 만원인가요? 정수로 반올림해 주세요.",
        select(f'{MEAN} AS "평균 거래금액(만원)"', *where),
        (real(0),),
        rules=(LIVE_ONLY,),
        base=count(*where),
    ).trap_cancelled()


@template("A04", "평균이 아닌 중앙값. 분기의 경계")
def a04(d: Draw) -> Draft:
    gu, p = d.gu(), d.quarter()
    where = (in_gu(gu), p.has())
    return Draft(
        f"{p}에 {gu}에서 거래된 아파트의 거래금액 중앙값은 몇 만원인가요? 정수로 반올림해 주세요.",
        select(f'{MEDIAN} AS "거래금액 중앙값(만원)"', *where),
        (real(0),),
        rules=(LIVE_ONLY,),
        base=count(*where),
    ).trap("중앙값 대신 평균을 냄", MEDIAN, MEAN)


@template("A05", "최고가. 해제된 거래가 그달의 최고가였던 달에서 뽑는다")
def a05(d: Draw) -> Draft:
    gu, p = d.gu(), d.month()
    return Draft(
        f"{p}에 {gu}에서 계약된 아파트 가운데 가장 비싼 거래의 금액은 몇 만원인가요?",
        select(f'{HIGHEST} AS "최고 거래금액(만원)"', in_gu(gu), p.has()),
        (INT,),
        rules=(LIVE_ONLY,),
    ).trap_cancelled()


@template("A06", "값 둘을 한 번에")
def a06(d: Draw) -> Draft:
    gu, p = d.gu(), d.quarter()
    return Draft(
        f"{p} {gu} 아파트 거래의 최저 금액과 최고 금액은 각각 몇 만원인가요? 두 값을 한 행에 적어 주세요.",
        select(
            f'min(t.deal_amount_manwon) AS "최저 거래금액(만원)",\n       {HIGHEST} AS "최고 거래금액(만원)"',
            in_gu(gu),
            p.has(),
        ),
        (INT, INT),
        rules=(LIVE_ONLY,),
    )


@template("A07", "법정동 하나. 구와 동을 함께 건다")
def a07(d: Draw) -> Draft:
    gu, p = d.gu(), d.year()
    dong = d.dong(gu, p)
    return Draft(
        f"{p}에 {gu} {dong}에서는 아파트가 몇 건 거래됐나요?",
        select('count(*) AS "거래 건수"', in_gu(gu), in_dong(dong), p.has()),
        (INT,),
        rules=(LIVE_ONLY,),
    ).trap_cancelled()


@template("A08", "두 해에 걸친 기간. 금액이 아닌 면적의 평균")
def a08(d: Draw) -> Draft:
    gu, y = d.gu(), d.year_number(last=2024)
    p = years(y, y + 1)
    dong = d.dong(gu, p)
    where = (in_gu(gu), in_dong(dong), p.has())
    return Draft(
        f"{y}년과 {y + 1}년 두 해 동안 {gu} {dong}에서 거래된 아파트의 평균 전용면적은 몇 ㎡인가요? "
        "소수 첫째 자리까지 반올림해 주세요.",
        select('avg(t.exclu_use_ar) AS "평균 전용면적(㎡)"', *where),
        (real(1),),
        rules=(LIVE_ONLY,),
        base=count(*where),
    ).trap_cancelled()


@template("A09", "합계. 만원을 억원으로 바꾼다")
def a09(d: Draw) -> Draft:
    p = d.year()
    return Draft(
        f"{p} 서울 아파트 매매의 거래금액을 모두 더하면 몇 억원인가요? 정수로 반올림해 주세요.",
        select('sum(t.deal_amount_manwon) / 10000.0 AS "거래금액 합계(억원)"', p.has()),
        (real(0),),
        rules=(LIVE_ONLY,),
        base=count(p.has()),
    ).trap_cancelled()


@template("A10", "단지 하나. 자료의 표기 그대로 부른다")
def a10(d: Draw) -> Draft:
    gu, p = d.gu(), d.year()
    apt = d.apt(gu, p)
    return Draft(
        f"{gu} {apt.dong}의 '{apt.called}' 단지는 {p}에 몇 건 거래됐나요?",
        select('count(*) AS "거래 건수"', is_apt(apt.seq), p.has()),
        (INT,),
        rules=(LIVE_ONLY, FIND_APT),
    ).trap_cancelled()


@template("A11", "단지 하나. 괄호와 띄어쓰기를 뺀 이름으로 부른다")
def a11(d: Draw) -> Draft:
    gu = d.gu()
    apt = d.apt(gu, FULL_YEARS, respell=True)
    called = apt.called if apt.called.endswith("아파트") else f"{apt.called} 아파트"
    return Draft(
        f"{gu} {apt.dong} {called}에서 {FULL_YEARS} 나온 가장 높은 거래금액은 몇 만원인가요?",
        select(f'{HIGHEST} AS "최고 거래금액(만원)"', is_apt(apt.seq), FULL_YEARS.has()),
        (INT,),
        rules=(LIVE_ONLY, FIND_APT),
    )


@template("A12", "거래마다 나눈 값의 평균")
def a12(d: Draw) -> Draft:
    gu, p = d.gu(), d.year()
    where = (in_gu(gu), p.has())
    return Draft(
        f"{p} {gu} 아파트의 ㎡당 거래금액은 평균 몇 만원인가요? 거래마다 거래금액을 전용면적으로 나눈 뒤 평균하고, "
        "소수 첫째 자리까지 반올림해 주세요.",
        select(f'avg({PRICE_PER_M2}) AS "㎡당 평균 거래금액(만원)"', *where),
        (real(1),),
        rules=(LIVE_ONLY,),
        base=count(*where),
    ).trap("금액 합을 면적 합으로 나눔", f"avg({PRICE_PER_M2})", "sum(t.deal_amount_manwon) / sum(t.exclu_use_ar)")


@template("A13", "단지 수. 이름이 아니라 단지 번호로 센다")
def a13(d: Draw) -> Draft:
    gu, p = d.gu(), d.year()
    return Draft(
        f"{p}에 {gu}에서 매매가 한 건이라도 있었던 아파트 단지는 모두 몇 곳인가요?",
        select('count(DISTINCT t.apt_seq) AS "단지 수"', in_gu(gu), p.has()),
        (INT,),
        rules=(LIVE_ONLY,),
    ).trap("단지 번호가 아니라 단지명으로 셈", "DISTINCT t.apt_seq", "DISTINCT t.apt_nm")


@template("A14", "금액이 아닌 항목(건축년도)의 최솟값")
def a14(d: Draw) -> Draft:
    gu, p = d.gu(), d.month()
    return Draft(
        f"{p}에 {gu}에서 거래된 아파트 가운데 가장 오래된 아파트는 몇 년에 지어졌나요?",
        select('min(t.build_year) AS "건축년도"', in_gu(gu), p.has()),
        (INT,),
        rules=(LIVE_ONLY,),
    )
