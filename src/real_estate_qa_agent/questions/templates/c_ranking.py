"""C. 순위와 비교: 묶어서 줄 세우거나 둘을 견준다.

순위 문항은 정답보다 한 줄 더 뽑는 SQL(ranking)을 함께 적는다. 값이 같은 줄이 있으면 버린다.
"""

from __future__ import annotations

from ..draft import FIND_APT, INT, LIVE_ONLY, TEXT, WHOLE_AREA, Draft, real, template
from ..draw import Draw, Rejected, year
from ..sql import (
    DIRECT,
    HIGHEST,
    MEAN,
    MEDIAN,
    PRICE_PER_M2,
    area_of,
    count,
    in_gu,
    in_gus,
    literal,
    select,
    smallest_group,
    with_step,
)


@template("C01", "구별로 묶어 앞의 몇 곳")
def c01(d: Draw) -> Draft:
    p, n = d.year(), d.pick((3, 5))

    def top(limit: int) -> str:
        return select(
            'r.sgg_nm AS "구", count(*) AS "거래 건수"',
            p.has(),
            tail=f"GROUP BY r.sgg_nm\nORDER BY count(*) DESC\nLIMIT {limit}",
        )

    return Draft(
        f"{p}에 아파트 매매 건수가 가장 많았던 구 {n}곳을 많은 순서로 알려 주세요. 구 이름과 건수를 적어 주세요.",
        top(n),
        (TEXT, INT),
        row_count=n,
        rules=(LIVE_ONLY,),
        ranking=top(n + 1),
    ).trap_cancelled()


@template("C02", "한 구 안에서 법정동별로 묶기")
def c02(d: Draw) -> Draft:
    gu, p = d.gu(), d.year()

    def top(limit: int) -> str:
        return select(
            't.umd_nm AS "법정동", count(*) AS "거래 건수"',
            in_gu(gu),
            p.has(),
            tail=f"GROUP BY t.umd_nm\nORDER BY count(*) DESC\nLIMIT {limit}",
        )

    return Draft(
        f"{p}에 {gu}에서 아파트 매매가 가장 많았던 법정동 3곳을 많은 순서로 알려 주세요. 동 이름과 건수를 적어 주세요.",
        top(3),
        (TEXT, INT),
        row_count=3,
        rules=(LIVE_ONLY,),
        ranking=top(4),
    ).trap_cancelled()


@template("C03", "단지별로 묶기. 이름이 아니라 단지 번호로 묶는다")
def c03(d: Draw) -> Draft:
    gu, p, n = d.gu(), d.year(), d.pick((3, 5))

    def top(limit: int) -> str:
        return select(
            'min(t.apt_nm) AS "단지명", count(*) AS "거래 건수"',
            in_gu(gu),
            p.has(),
            tail=f"GROUP BY t.apt_seq\nORDER BY count(*) DESC\nLIMIT {limit}",
        )

    return Draft(
        f"{p}에 {gu}에서 가장 많이 거래된 아파트 단지 {n}곳을 많은 순서로 알려 주세요. 단지명과 건수를 적어 주세요.",
        top(n),
        (TEXT, INT),
        row_count=n,
        rules=(LIVE_ONLY,),
        ranking=top(n + 1),
    ).trap_cancelled()


@template("C04", "평균이 가장 높거나 낮은 구 하나와 그 값")
def c04(d: Draw) -> Draft:
    p, (word, direction) = d.year(), d.pick((("높은", "DESC"), ("낮은", "ASC")))

    def top(limit: int) -> str:
        return select(
            f'r.sgg_nm AS "구", {MEAN} AS "평균 거래금액(만원)"',
            p.has(),
            tail=f"GROUP BY r.sgg_nm\nORDER BY {MEAN} {direction}\nLIMIT {limit}",
        )

    return Draft(
        f"{p}에 아파트 평균 거래금액이 가장 {word} 구는 어디이고, 그 평균은 몇 만원인가요? 정수로 반올림해 주세요. "
        "구 이름과 평균을 한 행에 적어 주세요.",
        top(1),
        (TEXT, real(0)),
        rules=(LIVE_ONLY,),
        base=smallest_group("r.sgg_nm", p.has()),
        ranking=top(2),
    ).trap_cancelled()


@template("C05", "두 구를 견주어 많은 쪽과 차이")
def c05(d: Draw) -> Draft:
    gus, p = d.gus(2), d.year()
    per_gu = select("r.sgg_nm, count(*) AS n", in_gus(gus), p.has(), tail="GROUP BY r.sgg_nm")
    return Draft(
        f"{p}에 {gus[0]}와 {gus[1]} 가운데 아파트 매매가 더 많았던 곳은 어디이고, 몇 건 더 많았나요? "
        "구 이름과 건수 차이를 한 행에 적어 주세요.",
        with_step(
            "per_gu",
            per_gu,
            'SELECT a.sgg_nm AS "거래가 더 많은 구", a.n - b.n AS "건수 차이"\n'
            "FROM per_gu AS a\n"
            "JOIN per_gu AS b ON a.sgg_nm <> b.sgg_nm\n"
            "WHERE a.n > b.n",
        ),
        (TEXT, INT),
        rules=(LIVE_ONLY,),
    ).trap_cancelled()


@template("C06", "두 구의 중앙값 차이")
def c06(d: Draw) -> Draft:
    gus, p = d.gus(2), d.half()
    where = (in_gus(gus), area_of(84), p.has())
    return Draft(
        f"{p} {gus[0]}와 {gus[1]}의 전용 84㎡ 아파트 거래금액 중앙값은 몇 만원 차이가 나나요? "
        "큰 값에서 작은 값을 빼고 정수로 반올림해 주세요.",
        with_step(
            "per_gu",
            select(f"r.sgg_nm, {MEDIAN} AS median", *where, tail="GROUP BY r.sgg_nm"),
            'SELECT max(median) - min(median) AS "중앙값 차이(만원)"\nFROM per_gu',
        ),
        (real(0),),
        rules=(LIVE_ONLY, WHOLE_AREA),
        base=smallest_group("r.sgg_nm", *where),
        needs=(
            (
                "84㎡ 거래가 두 구에 모두 있음",
                select("CASE WHEN count(DISTINCT r.sgg_nm) = 2 THEN 1 ELSE 0 END", *where),
            ),
        ),
    ).trap_cancelled()


@template("C07", "단지별 최고가로 줄 세우기. 거래가 아니라 단지의 순위")
def c07(d: Draw) -> Draft:
    gu, p = d.gu(), d.year()

    def top(limit: int) -> str:
        return select(
            f'min(t.apt_nm) AS "단지명", {HIGHEST} AS "최고 거래금액(만원)"',
            in_gu(gu),
            p.has(),
            tail=f"GROUP BY t.apt_seq\nORDER BY {HIGHEST} DESC\nLIMIT {limit}",
        )

    return Draft(
        f"{p}에 {gu}에서 거래된 아파트 단지마다 최고 거래금액을 구해 높은 순서로 3곳을 알려 주세요. "
        "단지명과 최고 거래금액(만원)을 적어 주세요.",
        top(3),
        (TEXT, INT),
        row_count=3,
        rules=(LIVE_ONLY,),
        ranking=top(4),
    ).trap_sql(
        "단지로 묶지 않고 비싼 거래를 늘어놓음",
        select(
            't.apt_nm AS "단지명", t.deal_amount_manwon AS "거래금액(만원)"',
            in_gu(gu),
            p.has(),
            tail="ORDER BY t.deal_amount_manwon DESC, t.apt_nm, t.deal_date\nLIMIT 3",
        ),
    )


@template("C08", "한 구의 순위. 25개 구를 줄 세운 뒤 하나를 고른다")
def c08(d: Draw) -> Draft:
    gu, p = d.gu(), d.year()
    per_gu = select(
        "r.sgg_nm, count(*) AS n, rank() OVER (ORDER BY count(*) DESC) AS place", p.has(), tail="GROUP BY r.sgg_nm"
    )
    same_place = f"SELECT place FROM per_gu WHERE sgg_nm = {literal(gu)}"
    return Draft(
        f"{p}에 서울 25개 구를 아파트 매매 건수가 많은 순서로 세우면 {gu}는 몇 번째인가요?",
        with_step("per_gu", per_gu, f'SELECT place AS "순위"\nFROM per_gu\nWHERE sgg_nm = {literal(gu)}'),
        (INT,),
        rules=(LIVE_ONLY,),
        needs=(
            (
                "건수가 같은 구가 없음",
                with_step(
                    "per_gu",
                    per_gu,
                    f"SELECT CASE WHEN count(*) = 1 THEN 1 ELSE 0 END FROM per_gu WHERE place = ({same_place})",
                ),
            ),
        ),
    )


@template("C09", "거래가 적은 동을 뺀 순위")
def c09(d: Draw) -> Draft:
    gu, p = d.gu(), d.year()
    enough = "\nHAVING count(*) >= 30"
    dongs = select("t.umd_nm", in_gu(gu), p.has(), tail=f"GROUP BY t.umd_nm{enough}")

    def top(limit: int) -> str:
        return select(
            f't.umd_nm AS "법정동", avg({PRICE_PER_M2}) AS "㎡당 평균 거래금액(만원)"',
            in_gu(gu),
            p.has(),
            tail=f"GROUP BY t.umd_nm{enough}\nORDER BY avg({PRICE_PER_M2}) DESC\nLIMIT {limit}",
        )

    return Draft(
        f"{p}에 {gu}에서 아파트가 30건 이상 거래된 법정동 가운데 ㎡당 거래금액의 평균이 가장 높은 동은 어디이고, "
        "그 평균은 몇 만원인가요? 거래마다 거래금액을 전용면적으로 나눈 값의 평균이고, 소수 첫째 자리까지 반올림해 "
        "주세요. 동 이름과 평균을 한 행에 적어 주세요.",
        top(1),
        (TEXT, real(1)),
        rules=(LIVE_ONLY,),
        base=count(in_gu(gu), p.has()),  # 동마다 30건 이상이라는 조건은 질문과 정답 SQL에 있다
        ranking=top(2),
        needs=(
            (
                "30건 이상인 동이 둘 이상",
                with_step("dongs", dongs, "SELECT CASE WHEN count(*) >= 2 THEN 1 ELSE 0 END FROM dongs"),
            ),
        ),
    ).trap("30건 조건을 빠뜨림", enough, "")


@template("C10", "건수가 아니라 비율로 줄 세우기")
def c10(d: Draw) -> Draft:
    p = d.year(first=2022)
    ratio = f"100.0 * count(*) FILTER (WHERE {DIRECT}) / count(*)"

    def top(limit: int, order: str = ratio) -> str:
        return select(
            f'r.sgg_nm AS "구", {ratio} AS "직거래 비율(%)"',
            p.has(),
            tail=f"GROUP BY r.sgg_nm\nORDER BY {order} DESC\nLIMIT {limit}",
        )

    return Draft(
        f"{p} 아파트 매매 가운데 직거래의 비율이 가장 높은 구 3곳을 높은 순서로 알려 주세요. 구 이름과 비율(%, 소수 "
        "첫째 자리까지 반올림)을 적어 주세요.",
        top(3),
        (TEXT, real(1)),
        row_count=3,
        rules=(LIVE_ONLY,),
        base=smallest_group("r.sgg_nm", p.has()),
        ranking=top(4),
    ).trap_sql("비율이 아니라 건수로 줄 세움", top(3, f"count(*) FILTER (WHERE {DIRECT})"))


@template("C11", "두 해를 견준 증가율로 줄 세우기")
def c11(d: Draw) -> Draft:
    # 2021년과 2022년에는 25개 구 모두 전년보다 거래가 줄어 '가장 많이 늘어난 구'가 없다.
    y = d.year_number(first=2023)
    before, after = year(y - 1), year(y)
    per_gu = select(
        f"r.sgg_nm,\n       count(*) FILTER (WHERE {before.has()}) AS before,\n"
        f"       count(*) FILTER (WHERE {after.has()}) AS after",
        tail="GROUP BY r.sgg_nm",
    )
    growth = "100.0 * (after - before) / before"

    def top(limit: int, order: str = growth) -> str:
        return with_step(
            "per_gu",
            per_gu,
            f'SELECT sgg_nm AS "구", {growth} AS "증가율(%)"\nFROM per_gu\nORDER BY {order} DESC\nLIMIT {limit}',
        )

    return Draft(
        f"{y}년 아파트 매매 건수가 전년보다 가장 큰 비율로 늘어난 구는 어디이고, 몇 퍼센트 늘었나요? 소수 첫째 자리까지 "
        "반올림해 주세요. 구 이름과 증가율을 한 행에 적어 주세요.",
        top(1),
        (TEXT, real(1)),
        rules=(LIVE_ONLY,),
        base=smallest_group("r.sgg_nm", before.has()),
        ranking=top(2),
        needs=(("늘어난 구가 있음", with_step("per_gu", per_gu, "SELECT count(*) FROM per_gu WHERE after > before")),),
    ).trap_sql("비율이 아니라 늘어난 건수로 줄 세움", top(1, "after - before"))


@template("C12", "구 평균을 서울 전체의 평균과 견주기")
def c12(d: Draw) -> Draft:
    p = d.year()
    per_gu = select(f"t.lawd_cd, {MEAN} AS mean", p.has(), tail="GROUP BY t.lawd_cd")
    whole = " ".join(select(MEAN, p.has()).split())
    higher = 'SELECT count(*) AS "구의 수"\nFROM per_gu\nWHERE mean > ({})'
    return Draft(
        f"{p}에 아파트 평균 거래금액이 서울 전체 거래의 평균보다 높은 구는 몇 곳인가요?",
        with_step("per_gu", per_gu, higher.format(whole)),
        (INT,),
        rules=(LIVE_ONLY,),
    ).trap_sql(
        "서울 전체 거래의 평균이 아니라 구 평균들의 평균과 견줌",
        with_step("per_gu", per_gu, higher.format("SELECT avg(mean) FROM per_gu")),
    )


@template("C13", "구 셋을 값으로 줄 세우기")
def c13(d: Draw) -> Draft:
    gus, p = d.gus(3), d.year()
    area = "avg(t.exclu_use_ar)"
    ordered = select(
        f'r.sgg_nm AS "구", {area} AS "평균 전용면적(㎡)"',
        in_gus(gus),
        p.has(),
        tail=f"GROUP BY r.sgg_nm\nORDER BY {area} DESC",
    )
    return Draft(
        f"{p}에 거래된 아파트의 평균 전용면적이 큰 순서로 {', '.join(gus)}를 줄 세워 주세요. 구 이름과 평균 전용면적"
        "(㎡, 소수 첫째 자리까지 반올림)을 적어 주세요.",
        ordered,
        (TEXT, real(1)),
        row_count=3,
        rules=(LIVE_ONLY,),
        base=smallest_group("r.sgg_nm", in_gus(gus), p.has()),
        ranking=ordered,  # 셋뿐이라 더 뽑을 줄이 없다
    ).trap_cancelled()


@template("C14", "같은 동의 두 단지 견주기")
def c14(d: Draw) -> Draft:
    gu, p = d.gu(), d.year()
    one = d.apt(gu, p)
    other = d.apt(gu, p, dong=one.dong)
    if one.seq == other.seq:
        raise Rejected("같은 단지를 두 번 뽑음")
    where = (f"t.apt_seq IN ({literal(one.seq)}, {literal(other.seq)})", p.has())

    def top(limit: int) -> str:
        return select(
            f'min(t.apt_nm) AS "단지명", {MEAN} AS "평균 거래금액(만원)"',
            *where,
            tail=f"GROUP BY t.apt_seq\nORDER BY {MEAN} DESC\nLIMIT {limit}",
        )

    return Draft(
        f"{gu} {one.dong}의 '{one.called}' 단지와 '{other.called}' 단지 가운데 {p} 평균 거래금액이 더 높은 곳은 "
        "어디이고, 그 평균은 몇 만원인가요? 정수로 반올림해 주세요. 단지명과 평균을 한 행에 적어 주세요.",
        top(1),
        (TEXT, real(0)),
        rules=(LIVE_ONLY, FIND_APT),
        base=smallest_group("t.apt_seq", *where),
        ranking=top(2),
    ).trap_cancelled()
