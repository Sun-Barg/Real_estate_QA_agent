"""I. 흔들리는 표기와 여러 뜻(v0.3).

자료와 다르게 적은 단지명, 줄여 쓴 구 이름과 날짜, 말로 적은 금액과 면적, 법정동 여럿을 가리키는 동 이름처럼 같은 것을
여러 꼴로 적는 질문이다. I01 ~ I03이 동 이름이고 dev에 하나가 든다. I01은 여러 구에 있는 동 이름이다(정답 규칙 ⑩).
나머지에서 셋이 든다(build.dev_groups).

다르게 적은 단지명이 한 단지만 가리키는지는 눈으로 보지 않고 reworded()가 그 동의 모든 단지명과 견주어 가린다. 관용적인
말의 읽는 법은 rule()로 등록해 rules에 적는다. 질문 글은 어떻게 읽어야 하는지를 말하지 않는다.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Callable

from ..draft import (
    DONG_IN_TWO_GUS,
    FIND_APT,
    INT,
    LABEL,
    LIVE_ONLY,
    PYEONG,
    TEXT,
    WHOLE_AREA,
    Draft,
    real,
    rule,
    template,
)
from ..draw import (
    DATA_LAST,
    FIRST_YEAR,
    FULL_YEARS,
    LAST_FULL_YEAR,
    MIN_APT_TRADES,
    PROMPT_EXAMPLE_APT,
    Apt,
    Draw,
    Period,
    Rejected,
    month,
    year,
)
from ..sql import (
    ALL,
    HIGHEST,
    LIVE,
    MEAN,
    MEDIAN,
    area_of,
    count,
    in_dong,
    in_gu,
    in_gus,
    is_apt,
    literal,
    select,
)

SAME_NAME = rule(
    "같은 이름의 단지",
    "이름으로 찾은 단지가 여럿이고 질문만으로 하나로 정할 수 없으면 단지별로 나눈 표로 답한다(시스템 프롬프트).",
)
DONG_IN_PARTS = rule(
    "'N가'로 나뉜 동 이름",
    "'성수동'처럼 자료에 '성수동1가'와 '성수동2가'로만 적혀 있는 동 이름은 그 모두로 읽는다.",
)
SHORT_GU = rule("구를 뗀 구 이름", "'송파 문정동'처럼 '구'를 떼고 적은 구 이름은 그 구로 읽는다.")
SHORT_DATE = rule(
    "줄여 쓴 날짜",
    "'23.11'이나 '23년 11월'처럼 두 자리로 적은 연도는 2000년대로 읽는다. '23.11~24.02'처럼 적은 기간은 앞 달의 "
    "첫날부터 뒤 달의 마지막 날까지로 읽는다.",
)
GANGNAM_THREE = rule("강남 3구", "'강남 3구'는 강남구, 서초구, 송파구로 읽는다.")
GU_NICKNAME = rule(
    "구 묶음의 줄임말",
    "'노도강'은 노원구, 도봉구, 강북구로, '마용성'은 마포구, 용산구, 성동구로, '금관구'는 금천구, 관악구, 구로구로 읽는다.",
)
PRICE_BAND = rule("N억원대", "'7억원대'는 7억원 이상 8억원 미만으로 읽는다.")
SHORT_PRICE = rule("줄여 쓴 금액", "'7억 5천'과 '7억 5,000'은 7억 5,000만원으로 읽는다.")

# 시스템 프롬프트에 예로 적힌 동과 단지명. 답을 보여 준 것과 같아 문항에 쓰지 않는다.
PROMPT_EXAMPLE_DONGS = ("신사동", "대치동")
PROMPT_EXAMPLE_NAME = "현대"

# 거래가 두 구에 적힌 단지의 번호. 실제 자료에 여섯이 있고, 거래 18행의 구 코드가 그 행의 주소와 다르게 적힌 것이다.
TWO_GU_SEQS = f"SELECT apt_seq FROM {ALL} GROUP BY apt_seq HAVING count(DISTINCT lawd_cd) > 1"


def during(p: Period) -> str:
    """'2024년에', '2020년부터 2025년까지'."""
    return p.label if p is FULL_YEARS else f"{p}에"


def some_period(d: Draw) -> Period:
    return d.pick((FULL_YEARS, *(year(y) for y in range(FIRST_YEAR, LAST_FULL_YEAR + 1))))


# 이름 하나가 법정동 여럿을 가리키는 동


def dong_in_two_gus(d: Draw, p: Period) -> str:
    """꼭 두 구에 있고, 그 기간에 두 구에서 모두 거래가 넉넉한 동 이름 하나.

    거래가 두 구에 적힌 단지는 빼고 센다. 그 단지 때문에 둘째 구에 생긴 동 이름은 그 구에 정말 있는 동이 아니다.
    """
    per_gu = (
        f"SELECT t.umd_nm, count(*) AS n FROM {LIVE} AS t "
        f"WHERE {p.has()} AND t.apt_seq NOT IN ({TWO_GU_SEQS}) GROUP BY t.umd_nm, t.lawd_cd"
    )
    rows = d.pool.rows(
        f"SELECT umd_nm FROM ({per_gu}) AS per_gu GROUP BY umd_nm "
        f"HAVING count(*) = 2 AND min(n) >= {MIN_APT_TRADES} ORDER BY umd_nm"
    )
    return d.pick([dong for (dong,) in rows if dong not in PROMPT_EXAMPLE_DONGS], what="두 구에 있는 동 이름")


# 구별로 나눠 답하라는 것을 알려 주게 되므로 질문은 구도 행의 순서도 말하지 않는다.
@template("I01", "두 구에 있는 동 이름을 구 없이 묻는 건수")
def i01(d: Draw) -> Draft:
    p = some_period(d)
    dong = dong_in_two_gus(d, p)
    where = (in_dong(dong), p.has())
    per_gu = 'r.sgg_nm AS "구", count(*) AS "거래 건수"'
    return (
        Draft(
            f"{during(p)} {dong}에서 거래된 아파트는 몇 건인가요?",
            select(per_gu, *where, tail="GROUP BY r.sgg_nm\nORDER BY r.sgg_nm"),
            (TEXT, INT),
            row_count=2,
            rules=(LIVE_ONLY, DONG_IN_TWO_GUS),
            any_order=True,
        )
        .trap_sql(
            "두 구의 거래를 하나로 더함",
            select('t.umd_nm AS "법정동", count(*) AS "거래 건수"', *where, tail="GROUP BY t.umd_nm"),
        )
        .trap_sql(
            "거래가 많은 구의 것만 셈",
            select(per_gu, *where, tail="GROUP BY r.sgg_nm\nORDER BY count(*) DESC\nLIMIT 1"),
        )
        .trap_cancelled()
    )


def dong_in_parts(d: Draw, p: Period) -> tuple[str, str]:
    """자료에 '1가', '2가'로만 나뉘어 적힌 동을 부르는 이름과, 나뉜 동을 모두 고르는 SQL 조건.

    그 이름 그대로인 동도 자료에 있으면 그 동만 뜻할 수 있어 쓰지 않는다. '한강로'처럼 '동'이 없는 이름도 길 이름으로
    읽힐 수 있어 쓰지 않는다. 한 구에 있고, 그 기간에 거래가 넉넉한 '가'가 둘은 있어야 한다.
    """
    named = d.pool.rows(f"SELECT DISTINCT t.umd_nm, t.lawd_cd FROM {ALL} AS t ORDER BY 1, 2")
    busy = {
        dong
        for (dong,) in d.pool.rows(
            f"SELECT t.umd_nm FROM {LIVE} AS t WHERE {p.has()} "
            f"GROUP BY t.umd_nm HAVING count(*) >= {MIN_APT_TRADES} ORDER BY 1"
        )
    }
    whole = {dong for dong, _ in named}
    parts: dict[str, list[str]] = defaultdict(list)
    gus: dict[str, set[str]] = defaultdict(set)
    for dong, gu in named:
        if (called := re.sub("(?<=동)[0-9]+가$", "", dong)) != dong:
            parts[called].append(dong)
            gus[called].add(gu)
    usable = [
        (called, f"t.umd_nm IN ({', '.join(literal(dong) for dong in dongs)})")
        for called, dongs in parts.items()
        if called not in whole and len(gus[called]) == 1 and len(busy.intersection(dongs)) >= 2
    ]
    return d.pick(usable, what="'N가'로 나뉜 동 이름")


@template("I02", "자료에 '1가', '2가'로 나뉘어 적힌 동을 하나로 부르는 건수")
def i02(d: Draw) -> Draft:
    p = some_period(d)
    called, in_parts = dong_in_parts(d, p)
    number = 'count(*) AS "거래 건수"'
    return (
        Draft(
            f"{called} 아파트 매매는 {during(p)} 모두 몇 건 있었나요?",
            select(number, in_parts, p.has()),
            (INT,),
            rules=(LIVE_ONLY, DONG_IN_PARTS),
        )
        .trap_sql("이름이 꼭 같은 동만 찾음", select(number, in_dong(called), p.has()))
        .trap_sql(
            "거래가 가장 많은 '가'만 셈",
            select(number, in_parts, p.has(), tail="GROUP BY t.umd_nm\nORDER BY count(*) DESC\nLIMIT 1"),
        )
        .trap_cancelled()
    )


@template("I03", "자료에 '1가', '2가'로 나뉘어 적힌 동을 하나로 부르는 최고가")
def i03(d: Draw) -> Draft:
    p = some_period(d)
    called, in_parts = dong_in_parts(d, p)
    highest = f'{HIGHEST} AS "최고 거래금액(만원)"'
    return Draft(
        f"{during(p)} {called}에서 가장 비싸게 거래된 아파트의 금액은 몇 만원인가요?",
        select(highest, in_parts, p.has()),
        (INT,),
        rules=(LIVE_ONLY, DONG_IN_PARTS),
    ).trap_sql(
        "거래가 가장 많은 '가'에서만 찾음",
        select(highest, in_parts, p.has(), tail="GROUP BY t.umd_nm\nORDER BY count(*) DESC, t.umd_nm\nLIMIT 1"),
    )


# 자료와 다르게 적은 단지명


def squeezed(name: str) -> str:
    return name.replace(" ", "")


def bare(name: str) -> str:
    """'아파트'를 뗀 단지명."""
    return squeezed(name).removesuffix("아파트")


# 같은 브랜드나 영문 약어를 적는 표기들. 질문에는 첫째로 적고, 자료가 이미 첫째로 적었으면 둘째로 적는다.
SPELLINGS = (
    ("e편한세상", "이편한세상", "e-편한세상", "이-편한세상"),
    ("아이파크", "IPARK", "I-PARK", "I'PARK"),
    ("SK뷰", "에스케이뷰", "SKVIEW"),
    ("SK", "에스케이"),
    ("KCC", "케이씨씨"),
    ("LG", "엘지"),
    ("GS", "지에스"),
    ("DMC", "디엠씨"),
    ("LH", "엘에이치"),
)
# 다른 영문 낱말의 한가운데인 GS나 SK는 브랜드가 아니다. 긴 표기를 먼저 찾는다(SKVIEW, SK).
SPELLED = re.compile(
    "(?<![A-Za-z])("
    + "|".join(sorted((re.escape(one) for group in SPELLINGS for one in group), key=len, reverse=True))
    + ")(?![A-Za-z])"
)


def spelling_group(spelled: str) -> tuple[str, ...]:
    return next(group for group in SPELLINGS if spelled in group)


def one_spelling(name: str) -> str:
    """브랜드를 모두 첫째 표기로 고치고 띄어쓰기를 없앤 단지명."""
    return squeezed(SPELLED.sub(lambda match: spelling_group(match[1])[0], name))


def dong_stem(dong: str) -> str:
    """동 이름에서 끝의 '동'이나 '동2가'를 뗀 말."""
    return re.fullmatch(r"(.+?)동?(?:[0-9]+가)?", dong)[1]


def core_name(name: str, dong: str) -> str:
    """앞에 적은 동 이름을 떼고 띄어쓰기, '아파트', 차수, 브랜드의 표기를 모두 같게 고친 단지명.

    가상동의 '가상동 우성 제2차'와 '우성2'가 같아진다.
    """
    plain = re.sub("제?([0-9]+)(?:차|단지)", r"\1", bare(one_spelling(name)))
    return re.sub(f"^{dong_stem(dong)}동?", "", plain)


def is_prompt_example(dong: str, name: str) -> bool:
    """시스템 프롬프트에 예로 적힌 동이나 단지명인지."""
    return dong in PROMPT_EXAMPLE_DONGS or PROMPT_EXAMPLE_APT in name or bare(name) == PROMPT_EXAMPLE_NAME


def named_like(text: str) -> str:
    """단지명에 text가 적힌 그대로 들어 있는 거래."""
    return f"t.apt_nm LIKE {literal('%' + text + '%')}"


def complexes(d: Draw, gu: str) -> list[tuple[str, str, str]]:
    """그 구의 모든 단지의 (동, 단지 번호, 단지명). 해제된 거래만 있는 단지도 든다."""
    return d.pool.rows(
        f"SELECT DISTINCT t.umd_nm, t.apt_seq, t.apt_nm FROM {ALL} AS t JOIN region AS r USING (lawd_cd) "
        f"WHERE {in_gu(gu)} ORDER BY 1, 2, 3"
    )


def reworded(
    d: Draw, gu: str, p: Period, reword: Callable[[str, str], str | None], may_be: Callable[[str, str], bool]
) -> Apt:
    """그 기간에 거래가 충분한 단지 하나를, 자료의 표기와 다른 이름으로 부른다.

    reword(단지명, 동 이름)는 그 단지를 부를 다른 이름이다. 없으면 None이다. may_be(부른 이름, 단지명)는 부른 이름이 그
    단지명을 가리킬 수도 있는지를 너그럽게 본다. 같은 동에서 가리킬 수 있는 단지가 그 하나뿐인 이름만 쓴다. 표기를 모두
    같게 고치면 이름이 같아지는 단지도 가리킬 수 있는 것으로 본다('가상 우성'은 가상동의 '우성'일 수도 있다).
    """
    everything = complexes(d, gu)
    traded = d.pool.rows(
        f"SELECT t.umd_nm, t.apt_seq, min(t.apt_nm) FROM {LIVE} AS t JOIN region AS r USING (lawd_cd) "
        f"WHERE {in_gu(gu)} AND {p.has()} AND t.apt_seq NOT IN ({TWO_GU_SEQS}) "
        f"GROUP BY 1, 2 HAVING count(*) >= {MIN_APT_TRADES} ORDER BY 1, 2"
    )
    found = []
    for dong, seq, name in traded:
        # 괄호에 동이나 지번을 적은 이름과 두 단지를 쉼표로 이은 이름은 사람이 그대로 부르지 않는다.
        if is_prompt_example(dong, name) or re.search(r"[()\[\],./~]", name):
            continue
        called = reword(name, dong)
        if called is None:
            continue
        core = core_name(called, dong)
        pointed = {
            other
            for place, other, spelled in everything
            if place == dong and (may_be(called, spelled) or core_name(spelled, dong) == core)
        }
        if pointed == {seq}:
            found.append(Apt(gu, dong, seq, name, called))
    return d.pick(found, what="다르게 적을 수 있는 단지")


# 앞뒤를 띄어 쓰는 말. 건설사와 브랜드의 이름이다. 뒤에 적은 말이 앞에 적은 말에 들어 있을 수 있다(자이, 자이르네).
BRANDS = (
    *("래미안", "힐스테이트", "푸르지오", "롯데캐슬", "아이파크", "자이르네", "자이언트", "자이엘라", "자이", "더샵"),
    *("센트레빌", "두산위브", "꿈에그린", "하늘채", "데시앙", "해모로", "쉐르빌", "스위첸", "베르디움", "아너스빌"),
    *("파밀리에", "신동아", "현대", "삼성", "우성", "한신", "쌍용", "대림", "벽산", "한양", "동아", "주공", "코오롱"),
    *("동부", "경남", "태영", "한화", "한진", "호반", "포스코"),
)


def spaced(name: str, dong: str) -> str | None:
    """동 이름과 브랜드의 앞뒤를 띄어 쓴 단지명('래미안가상파크'를 '래미안 가상 파크'로)."""
    stem = dong_stem(dong)
    # 대림동의 '대림'은 동인지 건설사인지, '가상동아이파크'의 '동아'는 어디서 끊기는지 글자만으로 가를 수 없다.
    if not re.fullmatch("[가-힣]+", name) or stem in BRANDS or re.search("동아(이파크|파트)", name):
        return None
    # '가상동아'는 '가상동 아'가 아니라 '가상 동아'다. 한 글자가 남는 동 이름은 '동'까지 적힌 것만 가른다.
    place = f"{stem}(?:동(?!아|부|신|양|원|문|성|일))?" if len(stem) > 1 else dong
    words = [word for word in re.split(f"({'|'.join((*BRANDS, place))})", name) if word]
    if len(words) < 2 or min(map(len, words)) < 2 or not set(words) & set(BRANDS):
        return None
    return " ".join(words)


def every_word_in(called: str, name: str) -> bool:
    return all(word in squeezed(name) for word in called.split())


@template("I04", "자료의 단지명에 띄어쓰기를 넣어 부른다")
def i04(d: Draw) -> Draft:
    gu, p = d.gu(), d.year()
    apt = reworded(d, gu, p, spaced, every_word_in)
    brand = next(word for word in apt.called.split() if word in BRANDS)
    here = (in_gu(gu), in_dong(apt.dong))
    where = (is_apt(apt.seq), p.has())
    mean = f'{MEAN} AS "평균 거래금액(만원)"'
    return (
        Draft(
            f"{gu} {apt.dong} '{apt.called}' 단지의 {p} 평균 거래금액은 몇 만원인가요? 정수로 반올림해 주세요.",
            select(mean, *where),
            (real(0),),
            rules=(LIVE_ONLY, FIND_APT),
            base=count(*where),
        )
        .trap_sql("적힌 이름 그대로 찾아 단지를 찾지 못함", select(mean, *here, named_like(apt.called), p.has()))
        .trap_sql("브랜드가 같은 다른 단지까지 평균함", select(mean, *here, named_like(brand), p.has()))
    )


NUMBERED = re.compile(r"(.*[^0-9])([0-9]{1,2})(차|단지|)")
# 번호만 적힌 이름은 이 말로 끝나는 것만 쓴다. 건설사 이름 뒤의 번호는 차수로, 묶음 이름 뒤의 번호는 단지로 부른다.
BUILT_IN_TURN = (
    *("우성", "한신", "대림", "동아", "극동", "건영", "경남", "삼호", "청구", "한양", "성원", "신안", "두산", "동성"),
    "한일",
)
BLOCKS = ("주공", "신시가지", "신트리", "푸른마을")


def renumbered(name: str, _dong: str) -> str | None:
    """차수나 단지 번호를 다르게 적은 단지명('한신2차'를 '한신 제2차'로, '한신2'를 '한신 2차'로)."""
    match = NUMBERED.fullmatch(name)
    if not match or len(match[1]) < 2:
        return None
    base, number, unit = match.groups()
    if unit == "차":
        return f"{base} 제{number}차"
    if unit == "단지" or base.endswith(BLOCKS):
        return f"{base} {number}단지"
    return f"{base} {number}차" if base.endswith(BUILT_IN_TURN) else None


def same_number(called: str, name: str) -> bool:
    """앞의 말이 들어 있고 그 번호가 어디에든 적힌 단지명인지."""
    base, number = re.fullmatch(r"(.+) 제?([0-9]+)(?:차|단지)", called).groups()
    before, found, after = squeezed(name).partition(squeezed(base))
    return bool(found) and re.search(rf"(?<![0-9]){number}(?![0-9])", f"{before} {after}") is not None


@template("I05", "단지명의 차수나 단지 번호를 자료와 다르게 적는다. 번호만 다른 단지가 같은 동에 있다")
def i05(d: Draw) -> Draft:
    gu, p = d.gu(), d.year()
    apt = reworded(d, gu, p, renumbered, same_number)
    base = apt.called.rsplit(" ", 1)[0]
    here = (in_gu(gu), in_dong(apt.dong))
    where = (is_apt(apt.seq), p.has())
    both = f'count(*) AS "거래 건수",\n       {MEAN} AS "평균 거래금액(만원)"'
    others = f"t.apt_nm ~ {literal('^' + re.escape(base) + ' ?[0-9]{1,2}(차|단지)?$')}"
    return (
        Draft(
            f"{gu} {apt.dong} '{apt.called}'는 {p}에 몇 건 거래됐고, 평균 거래금액은 몇 만원인가요? 평균은 정수로 "
            "반올림하고, 두 값을 한 행에 적어 주세요.",
            select(both, *where),
            (INT, real(0)),
            rules=(LIVE_ONLY, FIND_APT),
            base=count(*where),
            needs=(
                (
                    "번호만 다른 단지의 거래",
                    count(*here, others, f"t.apt_seq <> {literal(apt.seq)}", p.has()),
                ),
            ),
        )
        .trap_sql("적힌 이름 그대로 찾아 단지를 찾지 못함", select(both, *here, named_like(apt.called), p.has()))
        .trap_sql("번호를 보지 않고 이름이 같은 단지를 모두 셈", select(both, *here, named_like(base), p.has()))
    )


# '아파트'를 붙여 부르는 것이 자연스러운 이름의 끝. 건설사 이름이거나 거기에 차수가 붙은 것이다.
BUILDERS = (
    *("신동아", "현대", "삼성", "우성", "한신", "쌍용", "대림", "벽산", "한양", "동아", "삼익", "미성", "건영", "경남"),
    *("극동", "동신", "청구", "진흥", "한라", "두산", "금호", "대우", "롯데", "동부", "풍림", "코오롱", "성원", "신원"),
)


def suffixed(name: str, _dong: str) -> str | None:
    """'아파트'를 붙이거나 뗀 단지명. '아파트'가 이미 붙어 있으면 떼고, 건설사 이름으로 끝나면 붙인다."""
    if not re.fullmatch("[가-힣0-9]+", name):
        return None
    if name.endswith("아파트"):
        # '가상동아파트'에서 떼면 동 이름처럼 보인다.
        return bare(name) if len(bare(name)) > 1 and not bare(name).endswith("동") else None
    return f"{name}아파트" if re.search(f"({'|'.join(BUILDERS)})([0-9]+차)?$", name) else None


def same_but_suffix(called: str, name: str) -> bool:
    return bare(called) in squeezed(name)


@template("I06", "단지명에 '아파트'를 붙이거나 떼고 부른다")
def i06(d: Draw) -> Draft:
    gu, p = d.gu(), d.year()
    apt = reworded(d, gu, p, suffixed, same_but_suffix)
    where = (is_apt(apt.seq), p.has())
    both = f'min(t.deal_amount_manwon) AS "최저 거래금액(만원)",\n       {HIGHEST} AS "최고 거래금액(만원)"'
    return Draft(
        f"{p}에 {gu} {apt.dong} '{apt.called}'에서 거래된 가장 낮은 금액과 가장 높은 금액은 각각 몇 만원인가요? 두 값을 "
        "한 행에 적어 주세요.",
        select(both, *where),
        (INT, INT),
        rules=(LIVE_ONLY, FIND_APT),
        needs=(("금액이 다른 거래", select("(count(DISTINCT t.deal_amount_manwon) > 1)::int", *where)),),
    ).trap_sql(
        "이름이 꼭 같은 단지만 찾아 찾지 못함",
        select(both, in_gu(gu), in_dong(apt.dong), f"t.apt_nm = {literal(apt.called)}", p.has()),
    )


def rebranded(name: str, _dong: str) -> str | None:
    """브랜드의 표기를 바꾼 단지명('가상e-편한세상'을 '가상e편한세상'으로, '가상아이파크'를 '가상IPARK'로)."""
    if not re.fullmatch("[가-힣0-9 ]*#[가-힣0-9 ]*", SPELLED.sub("#", name)):
        return None
    return SPELLED.sub(lambda match: spelling_group(match[1])[match[1] == spelling_group(match[1])[0]], name)


def same_brand(called: str, name: str) -> bool:
    return one_spelling(called) in one_spelling(name)


@template("I07", "단지명의 브랜드나 영문 약어를 자료와 다른 표기로 적는다")
def i07(d: Draw) -> Draft:
    gu, p = d.gu(), some_period(d)
    apt = reworded(d, gu, p, rebranded, same_brand)
    highest = f'{HIGHEST} AS "최고 거래금액(만원)"'
    return Draft(
        f"{during(p)} {gu} {apt.dong} '{apt.called}' 단지에서 나온 가장 높은 거래금액은 몇 만원인가요?",
        select(highest, is_apt(apt.seq), p.has()),
        (INT,),
        rules=(LIVE_ONLY, FIND_APT),
    ).trap_sql(
        "적힌 이름 그대로 찾아 단지를 찾지 못함",
        select(highest, in_gu(gu), in_dong(apt.dong), named_like(apt.called), p.has()),
    )


# 줄여 쓴 지역과 날짜


@template("I08", "'구'를 떼고 적은 구 이름과 동 이름")
def i08(d: Draw) -> Draft:
    gu, p, size = d.gu(), d.year(), 84
    short = gu.removesuffix("구")
    dong = d.dong(gu, p)
    names = {name for name, _, _ in complexes(d, gu)}
    # '중 신당동'이라고는 적지 않는다. '송파 송파동'은 어색하고, '당산동'은 '당산동4가'까지 뜻할 수 있다.
    odd = len(short) < 2 or dong.startswith(short) or any(name != dong and name.startswith(dong) for name in names)
    if odd or dong in PROMPT_EXAMPLE_DONGS:
        raise Rejected("줄여 쓰면 어색하거나 여러 동을 가리킬 수 있거나 시스템 프롬프트에 예로 적힌 동 이름")
    where = (in_gu(gu), in_dong(dong), area_of(size), p.has())
    median = f'({MEDIAN})::numeric AS "거래금액 중앙값(만원)"'
    return (
        Draft(
            f"{p} {short} {dong} 전용 {size}㎡ 아파트의 거래금액 중앙값은 몇 만원인가요? 정수로 반올림해 주세요.",
            select(median, *where),
            (real(0),),
            rules=(LIVE_ONLY, WHOLE_AREA, SHORT_GU),
            base=count(*where),
        )
        .trap("구 이름을 적힌 그대로 견줘 거래를 찾지 못함", in_gu(gu), in_gu(short))
        .trap_area(size)
    )


def short_span(d: Draw) -> tuple[str, Period, Period]:
    """줄여 쓴 기간의 글과 그 기간, 그리고 끝 달을 빠뜨린 기간. 석 달부터 여덟 달까지이고 해를 넘기도 한다."""
    (y, m), length = d.month_number(), d.pick(range(3, 9))
    last_y, last_m = y + (m + length - 2) // 12, (m + length - 2) % 12 + 1
    if (last_y, last_m) > DATA_LAST:
        raise Rejected("자료의 기간을 벗어남")
    first, last = month(y, m), month(last_y, last_m)
    label = d.pick(
        (
            f"{y % 100}.{m:02d}~{last_y % 100}.{last_m:02d}",
            f"'{y % 100}.{m}월~'{last_y % 100}.{last_m}월",
            f"{y % 100}년 {m}월~{last_y % 100}년 {last_m}월",
            f"{y}.{m}~{last_y}.{last_m}",
        )
    )
    return label, Period(label, first.start, last.end), Period(label, first.start, last.start)


@template("I09", "줄여 쓴 날짜로 말한 기간. 끝 달이 든다")
def i09(d: Draw) -> Draft:
    gu, (label, p, without_last_month) = d.gu(), short_span(d)
    return (
        Draft(
            f"{label} {gu} 아파트 매매는 모두 몇 건인가요?",
            select('count(*) AS "거래 건수"', in_gu(gu), p.has()),
            (INT,),
            rules=(LIVE_ONLY, SHORT_DATE),
        )
        .trap("끝 달을 빠뜨림", p.has(), without_last_month.has())
        .trap_cancelled()
    )


GANGNAM_THREE_GUS = ["강남구", "서초구", "송파구"]


@template("I10", "'강남 3구'의 거래금액 합계")
def i10(d: Draw) -> Draft:
    p = d.pick((d.year(), d.half(), d.quarter()))
    return (
        Draft(
            f"{p}에 강남 3구에서 거래된 아파트의 거래금액을 모두 더하면 몇 억원인가요? 정수로 반올림해 주세요.",
            select('sum(t.deal_amount_manwon) / 10000.0 AS "거래금액 합계(억원)"', in_gus(GANGNAM_THREE_GUS), p.has()),
            (real(0),),
            rules=(LIVE_ONLY, GANGNAM_THREE),
        )
        .trap("강남구만 셈", in_gus(GANGNAM_THREE_GUS), in_gu("강남구"))
        .trap_cancelled()
    )


# (줄임말, 뜻하는 구, 잘못 읽은 구, 그 실수)
NICKNAMES = (
    ("노도강", ["노원구", "도봉구", "강북구"], ["노원구", "도봉구", "강동구"], "강북구를 강동구로 읽음"),
    ("마용성", ["마포구", "용산구", "성동구"], ["마포구", "용산구", "성북구"], "성동구를 성북구로 읽음"),
    ("금관구", ["금천구", "관악구", "구로구"], ["금천구", "관악구"], "구로구를 빠뜨림"),
)


@template("I11", "줄임말로 부른 구 묶음의 구별 평균")
def i11(d: Draw) -> Draft:
    p, (called, gus, wrong, mistake) = d.pick((d.year(), d.half())), d.pick(NICKNAMES)
    table = select(
        f'r.sgg_nm AS "구", {MEAN} AS "평균 거래금액(만원)"',
        in_gus(gus),
        p.has(),
        tail=f"GROUP BY r.sgg_nm\nORDER BY {MEAN} DESC",
    )
    return (
        Draft(
            f"{p} {called} 아파트의 평균 거래금액을 구별로 알려 주세요. 평균이 높은 구부터 순서대로, 구 이름과 "
            "평균(만원, 정수로 반올림)을 적어 주세요.",
            table,
            (TEXT, real(0)),
            row_count=3,
            rules=(LIVE_ONLY, GU_NICKNAME),
            ranking=table,
        )
        .trap(mistake, in_gus(gus), in_gus(wrong))
        .trap_cancelled()
    )


# 이름이 같은 단지가 한 구에 여럿


def shared_name(d: Draw, gu: str, p: Period) -> tuple[str, int]:
    """그 구의 둘 이상의 단지가 꼭 같은 이름으로 쓰는 단지명과 단지의 수. 모두 그 기간에 거래가 있다.

    그 말이 든 다른 이름의 단지가 그 구에 있으면 어디까지가 후보인지가 갈리므로 쓰지 않는다. 같은 동에 둘이 있는 이름도
    쓰지 않는다. 지번이 이웃해 한 단지로 부를 만한 것이 있다.
    """
    seqs: dict[str, set[str]] = defaultdict(set)
    dongs: dict[str, set[str]] = defaultdict(set)
    for dong, seq, name in complexes(d, gu):
        seqs[name].add(seq)
        dongs[name].add(dong)
    traded = {
        seq
        for (seq,) in d.pool.rows(
            f"SELECT DISTINCT t.apt_seq FROM {LIVE} AS t JOIN region AS r USING (lawd_cd) "
            f"WHERE {in_gu(gu)} AND {p.has()} AND t.apt_seq NOT IN ({TWO_GU_SEQS}) ORDER BY 1"
        )
    }
    found = []
    for name, own in sorted(seqs.items()):
        word = bare(name)
        if not 2 <= len(own) <= 5 or not own <= traded or not re.fullmatch("[가-힣]{2,}", word):
            continue
        pointed = {seq for other, group in seqs.items() if same_brand(word, other) for seq in group}
        if pointed == own and len(dongs[name]) == len(own) and word != PROMPT_EXAMPLE_NAME:
            found.append((name, len(own)))
    return d.pick(found, what="같은 이름의 단지")


@template("I12", "한 구에 같은 이름의 단지가 여럿이다. 단지별로 나눈다")
def i12(d: Draw) -> Draft:
    gu, p = d.gu(), d.year()
    name, n = shared_name(d, gu, p)
    called = f"'{name}'" if name.endswith("아파트") else f"'{name}' 아파트"
    where = (in_gu(gu), f"t.apt_nm = {literal(name)}", p.has())
    per_apt = f'min(t.umd_nm) || {literal(" ")} || min(t.apt_nm) AS "단지", count(*) AS "거래 건수"'
    return (
        Draft(
            f"{gu} {called}는 {p}에 몇 건 거래됐나요?",
            select(per_apt, *where, tail="GROUP BY t.apt_seq\nORDER BY t.apt_seq"),
            (LABEL, INT),
            row_count=n,
            rules=(LIVE_ONLY, FIND_APT, SAME_NAME),
            any_order=True,
        )
        .trap_sql(
            "이름이 같은 단지를 하나로 더함",
            select('t.apt_nm AS "단지", count(*) AS "거래 건수"', *where, tail="GROUP BY t.apt_nm"),
        )
        .trap_sql(
            "거래가 가장 많은 단지 하나만 답함",
            select(per_apt, *where, tail="GROUP BY t.apt_seq\nORDER BY count(*) DESC, t.apt_seq\nLIMIT 1"),
        )
    )


# 말로 적은 금액과 면적


@template("I13", "금액을 말로 적은 조건('7억원대', '7억 5천')")
def i13(d: Draw) -> Draft:
    gu, p, n = d.gu(), d.year(), d.pick((*range(4, 10), *range(11, 20)))
    price, eok = "t.deal_amount_manwon", 10_000
    # (질문에 적는 말, 조건, 읽는 법, 경계를 잘못 넣거나 뺀 조건, 그 실수, 금액을 잘못 읽은 조건)
    asked, condition, reading, edge, mistake, misread = d.pick(
        (
            (
                f"{n}억원대에",
                f"{price} >= {n * eok} AND {price} < {(n + 1) * eok}",
                PRICE_BAND,
                f"{price} >= {n * eok} AND {price} <= {(n + 1) * eok}",
                f"{n + 1}억원인 거래를 넣음",
                f"{price} = {n * eok}",
            ),
            (
                f"{n}억 5천 이상에",
                f"{price} >= {n * eok + 5_000}",
                SHORT_PRICE,
                f"{price} > {n * eok + 5_000}",
                "경계의 금액을 빠뜨림",
                f"{price} >= {n * eok + 500}",
            ),
            (
                f"{n}억 5,000 이하로",
                f"{price} <= {n * eok + 5_000}",
                SHORT_PRICE,
                f"{price} < {n * eok + 5_000}",
                "경계의 금액을 빠뜨림",
                f"{price} <= {n * eok + 500}",
            ),
        )
    )
    return (
        Draft(
            f"{p}에 {gu}에서 {asked} 거래된 아파트는 몇 건인가요?",
            select('count(*) AS "거래 건수"', in_gu(gu), condition, p.has()),
            (INT,),
            rules=(LIVE_ONLY, reading),
        )
        .trap(mistake, condition, edge)
        .trap("금액을 다른 뜻으로 읽음", condition, misread)
    )


@template("I14", "평으로 말한 면적의 범위가 차지하는 비율")
def i14(d: Draw) -> Draft:
    gu, p, (low, high) = d.gu(), d.pick((d.year(), d.half())), d.pick(((15, 20), (20, 25), (25, 30), (30, 40)))
    pyeong = "t.exclu_use_ar / 3.3058"
    where = (in_gu(gu), p.has())
    return (
        Draft(
            f"{p} {gu} 아파트 매매 가운데 전용면적이 {low}평 이상 {high}평 미만인 거래는 몇 %인가요? 소수 첫째 자리까지 "
            "반올림해 주세요.",
            select(
                f"100.0 * count(*) FILTER (WHERE {pyeong} >= {low} AND {pyeong} < {high}) / count(*) "
                'AS "그 면적의 비율(%)"',
                *where,
            ),
            (real(1),),
            rules=(LIVE_ONLY, PYEONG),
            base=count(*where),
        )
        .trap("평을 ㎡로 바꾸지 않음", pyeong, "t.exclu_use_ar")
        .trap("평을 정수로 반올림해 고름", pyeong, "round(t.exclu_use_ar / 3.3058)")
    )
