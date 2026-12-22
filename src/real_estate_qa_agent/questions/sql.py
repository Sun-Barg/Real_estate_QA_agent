"""틀이 함께 쓰는 SQL 조각. apt_trade는 t, region은 r로 부른다."""

from __future__ import annotations

from textwrap import indent

LIVE = "apt_trade_not_cancelled"  # 해제된 거래를 뺀 뷰
ALL = "apt_trade"  # 해제된 거래까지 든 표

MEAN = "avg(t.deal_amount_manwon)"
MEDIAN = "percentile_cont(0.5) WITHIN GROUP (ORDER BY t.deal_amount_manwon)"
HIGHEST = "max(t.deal_amount_manwon)"
PRICE_PER_M2 = "t.deal_amount_manwon / t.exclu_use_ar"
CANCELLED = "t.cdeal_type = 'O'"
DIRECT = "t.dealing_gbn = '직거래'"
YEAR = "extract(year FROM t.deal_date)"


def literal(text: str) -> str:
    """SQL의 글자 값. 이름에 작은따옴표가 든 단지가 둘 있다."""
    return "'" + text.replace("'", "''") + "'"


def select(what: str, *conditions: str, table: str = LIVE, tail: str = "") -> str:
    """SELECT 문 하나를 적는다. 구 이름(r.sgg_nm)을 쓸 때만 region을 잇는다."""
    lines = [f"SELECT {what}", f"FROM {table} AS t"]
    if "r.sgg_nm" in " ".join((what, *conditions, tail)):
        lines.append("JOIN region AS r USING (lawd_cd)")
    if conditions:
        lines.append("WHERE " + "\n  AND ".join(conditions))
    if tail:
        lines.append(tail)
    return "\n".join(lines)


def with_step(name: str, step: str, final: str) -> str:
    """앞 단계의 결과에 이름을 붙이고(WITH) 그것을 읽는 쿼리를 적는다."""
    return f"WITH {name} AS (\n{indent(step, '    ')}\n)\n{final}"


def count(*conditions: str, table: str = LIVE) -> str:
    """조건에 맞는 거래 수를 세는 SQL."""
    return select("count(*) AS n", *conditions, table=table)


def smallest_group(key: str, *conditions: str, table: str = LIVE) -> str:
    """key로 묶어 센 거래 수 가운데 가장 작은 값을 내는 SQL."""
    groups = select("count(*) AS n", *conditions, table=table, tail=f"GROUP BY {key}")
    return with_step("groups", groups, "SELECT min(n) FROM groups")


def in_gu(gu: str) -> str:
    return f"r.sgg_nm = {literal(gu)}"


def in_gus(gus: list[str]) -> str:
    return f"r.sgg_nm IN ({', '.join(literal(gu) for gu in gus)})"


def in_dong(dong: str) -> str:
    return f"t.umd_nm = {literal(dong)}"


def is_apt(seq: str) -> str:
    return f"t.apt_seq = {literal(seq)}"


def area_of(size: int) -> str:
    """'전용 84㎡'처럼 정수로 말한 면적(시스템 프롬프트의 읽는 법)."""
    return f"t.exclu_use_ar >= {size} AND t.exclu_use_ar < {size + 1}"
