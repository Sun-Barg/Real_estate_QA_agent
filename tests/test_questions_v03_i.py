"""v0.3 세트의 종류 I(흔들리는 표기와 여러 뜻)의 틀을 본다.

가짜 도시(fake_city.py)에 표기를 바꿔 부를 수 있는 단지들을 더해 문항을 만들고, 질문 글을 정규식으로 읽어 거래 목록에서
SQL 없이 다시 센 값과 견준다. 틀이 보려는 상황(법정동 여럿을 가리키는 동 이름, 자료와 다른 표기, 같은 이름의 단지 여럿)이
뽑힌 값에서 실제로 벌어지는지도 다시 세면서 본다. 벌어지지 않으면 AssertionError로 알린다.

질문의 단지명을 자료의 단지와 잇는 일은 틀의 함수를 부르지 않고 여기서 다른 방법으로 한다.
"""

from __future__ import annotations

import random
import re
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import pytest
from conftest import temporary_agent, temporary_schema
from fake_city import MONTHS, Complex, _trade, load_city, make_city
from recount import (
    APT,
    DONG,
    GU,
    WHEN,
    Book,
    Deal,
    Row,
    amounts,
    deals_of,
    grouped,
    mean,
    middle,
    percent,
    rows_differ,
)

from real_estate_qa_agent.answer import Status
from real_estate_qa_agent.parse import Trade
from real_estate_qa_agent.questions.build import Drawn, draw_question
from real_estate_qa_agent.questions.draft import (
    DONG_IN_TWO_GUS,
    FIND_APT,
    INT,
    LABEL,
    LIVE_ONLY,
    PYEONG,
    RULE_MEANINGS,
    TEXT,
    WHOLE_AREA,
    Draft,
    real,
)
from real_estate_qa_agent.questions.draw import FULL_YEARS, Draw, Period, Pool, Rejected, year
from real_estate_qa_agent.questions.spec import Kind, Question, RowOrder
from real_estate_qa_agent.questions.templates import i_wording, templates_of
from real_estate_qa_agent.regions import SEOUL_GU, Region
from real_estate_qa_agent.sqltool import SqlTool

# 세트를 굳힐 때 쓰는 seed(questions.SEEDS)는 여기서 쓰지 않는다.
SEED = "가짜 도시"
TEMPLATES = {template_id: template for template_id, template in templates_of("v0.3").items() if template_id[0] == "I"}
REGIONS = {region.sgg_nm: region for region in SEOUL_GU}


# 가짜 도시에 더하는 거래


def brand_names(place: str) -> tuple[str, ...]:
    """표기를 바꿔 부를 수 있는 단지명들과, 바꾸면 둘을 가리키게 되는 단지명들. place는 단지명에 적는 동 이름이다."""
    return (
        # 띄어 쓴 이름. '○○ 자이'로 부르면 '○○중앙자이'도 뜻할 수 있다.
        *(f"래미안{place}파크", "래미안하늘", f"{place}자이", f"{place}중앙자이", f"{place}동아이파크"),
        # '가상 한양'이나 '가상우성 2차'는 가상동의 '한양'이나 '우성2'일 수도 있다.
        *(f"{place}한양", "한양", f"{place}우성2"),
        # 차수와 단지 번호. '보람 제3차'로 부르면 '보람3'도 뜻할 수 있다. 12는 1이나 2가 아니다.
        *("우성1", "우성2", "우성5차", "우성12", "보람3", "보람3차", "보람4차"),
        # 괄호에 지번이 든 이름은 사람이 그대로 부르지 않는다.
        *(f"{place}주공4", f"{place}주공6", "은하수7단지", "은하수8단지", "은가람(9-1)2차"),
        # '하늘마을 제3차'에는 번호만 다른 단지가 없다.
        *("하늘마을", "하늘마을3차"),
        # '아파트'를 붙이거나 뗀 이름
        *("나루대림아파트", "소담극동", "삼익3차"),
        # 브랜드의 표기. '소담에스케이'로 부르면 '소담에스케이2'도 뜻할 수 있다. GS가 든 영문 낱말은 브랜드가 아니다.
        *("e-편한세상보람", "이편한세상하늘", "소담SK", "소담에스케이2", "하늘EGSoul"),
    )


# (구, 동, 단지명에 적는 동 이름). 대치동은 시스템 프롬프트에 예로 적힌 동이라 문항에 나오면 안 된다.
BRAND_DONGS = (
    ("노원구", "가상동", "가상"),
    ("송파구", "나루동2가", "나루"),
    ("성북구", "솔동", "솔동"),
    ("강남구", "대치동", "대치"),
)


# '1가', '2가'로 나뉜 동. (구, 동, 단지명, 달마다 두 번씩 거래가 날 확률)
SPLIT_DONGS = (
    ("영등포구", "물빛동1가", "버들", 0.5),
    ("영등포구", "물빛동2가", "물레", 0.9),
    ("영등포구", "물빛동3가", "돌담", 0.05),
    ("성동구", "꽃재동1가", "버들", 0.9),
    ("성동구", "꽃재동4가", "물레", 0.6),
    # 이름이 꼭 같은 동도 있어 그 동만 뜻할 수 있다.
    ("중구", "샘터동", "버들", 0.75),
    ("중구", "샘터동1가", "물레", 0.75),
    ("중구", "샘터동2가", "돌담", 0.75),
    # 두 구에 갈려 있다.
    ("종로구", "갈림동1가", "버들", 0.75),
    ("중구", "갈림동2가", "싸리", 0.75),
    # 거래가 넉넉한 '가'가 하나뿐이다.
    ("종로구", "외딴동1가", "물레", 0.75),
    ("종로구", "외딴동2가", "돌담", 0.05),
    # '동'이 없는 이름은 길 이름으로도 읽힌다.
    ("용산구", "물길로1가", "버들", 0.75),
    ("용산구", "물길로2가", "싸리", 0.75),
)


def more_trades(seed: int = 23) -> list[Trade]:
    rng = random.Random(seed)
    trades: list[Trade] = []

    def add(region: Region, apt: Complex, chance: float) -> None:
        for y, m in MONTHS:
            for _ in range(2):
                if rng.random() < chance:
                    day = date(y, m, rng.choice((1, rng.randint(1, 28), 28)))
                    area = Decimal(rng.choice(apt.areas))
                    trades.append(_trade(rng, region, apt, day, area, rng.randint(1, 20), 0.1, 0.08))

    def apartment(dong: str, seq: str, name: str) -> Complex:
        return Complex(dong, seq, name, 1.0, 2005, 20, ["59.96", "84.0", "84.97"], rng.uniform(800, 1_500))

    for gu, dong, place in BRAND_DONGS:
        for number, name in enumerate(brand_names(place), start=101):
            add(REGIONS[gu], apartment(dong, f"{REGIONS[gu].lawd_cd}-{number}", name), 0.75)
    # 단지 하나의 거래가 두 구에 적혀, 동 이름이 두 구에 생긴다. 둘째 구에서는 거래가 드물어 없는 해도 있다. 그 구에 정말
    # 있는 동이 아니므로 동 이름을 묻는 문항에 나오면 안 되고, 구를 말해도 거래가 갈리므로 다르게 부르는 문항에도 나오면
    # 안 된다.
    border = apartment("가상동", "11350-9001", "경계우성")
    add(REGIONS["노원구"], border, 0.75)
    add(REGIONS["도봉구"], border, 0.05)
    for gu, dong, name in (
        # 프롬프트에 예로 적힌, 두 구에 있는 동 이름
        *(("강남구", "신사동", "가온나루"), ("은평구", "신사동", "가온나루")),
        # '구'를 떼면 '노원 노원동'이 되는 동 이름과, '나루동2가'까지 뜻할 수 있는 동 이름
        *(("노원구", "노원동", "들꽃마을"), ("송파구", "나루동", "들꽃마을")),
        # 같은 이름의 단지 둘. 그 말이 든 다른 이름의 단지도 있다.
        *(("성북구", "솔동", "은빛마을"), ("성북구", "들동", "은빛마을"), ("성북구", "들동", "큰은빛마을")),
        # 같은 동에 있는 같은 이름의 단지 둘. 한 단지로 부를 만하다.
        *(("성북구", "들동", "샛별마을"), ("성북구", "들동", "샛별마을")),
    ):
        number = 201 + len({trade.apt_seq for trade in trades})
        for _ in range(3):  # 한 해에 거래가 서른 건이 넘게 한다
            add(REGIONS[gu], apartment(dong, f"{REGIONS[gu].lawd_cd}-{number}", name), 0.75)
    for number, (gu, dong, name, chance) in enumerate(SPLIT_DONGS, start=901):
        add(REGIONS[gu], apartment(dong, f"{REGIONS[gu].lawd_cd}-{number}", name), chance)
    return trades


@dataclass(frozen=True)
class City:
    book: Book
    pool: Pool
    tool: SqlTool
    drawn: dict[str, Drawn]

    @property
    def questions(self) -> dict[str, Question]:
        return {template_id: item.question for template_id, item in self.drawn.items()}


@pytest.fixture(scope="module")
def city() -> Iterator[City]:
    with temporary_schema() as owner, temporary_agent(owner) as agent_db:
        trades = [*make_city(), *more_trades()]
        load_city(owner, trades)
        pool, tool = Pool(agent_db.agent), SqlTool(agent_db.agent)
        drawn = {template_id: draw_question(template, SEED, pool, tool) for template_id, template in TEMPLATES.items()}
        yield City(Book(deals_of(trades)), pool, tool, drawn)


# 질문 글을 읽어 다시 센다

Reader = Callable[..., list[Row]]
READERS: dict[str, tuple[re.Pattern[str], Reader]] = {}

SPAN = r"(?P<when>\d{4}년부터 \d{4}년까지|\d{4}년)"
WHOLE = r" 정수로 반올림해 주세요\."
TENTH = r" 소수 첫째 자리까지 반올림해 주세요\."


def reads(template_id: str, *parts: str) -> Callable[[Reader], Reader]:
    def register(reader: Reader) -> Reader:
        READERS[template_id] = (re.compile("".join(parts)), reader)
        return reader

    return register


def recount(question: Question, book: Book) -> list[Row]:
    pattern, reader = READERS[question.id]
    found = pattern.fullmatch(question.question)
    assert found, f"질문 글을 읽지 못했습니다: {question.question}"
    return reader(book, **found.groupdict())


def differences(question: Question, book: Book) -> list[str]:
    try:
        return rows_differ(question, recount(question, book))
    except AssertionError as exc:
        return [f"{question.id}: {exc}"]


def by_gu(deals: Iterable[Deal]) -> dict[str, list[Deal]]:
    """구별로 나눈 거래. 구 이름의 가나다순이다."""
    return dict(sorted(grouped(deals, lambda deal: deal.gu).items()))


@reads("I01", SPAN, r"에? ", DONG, r"에서 거래된 아파트는 몇 건인가요\?")
def _(book: Book, when: str, dong: str) -> list[Row]:
    assert dong not in ("신사동", "대치동"), "시스템 프롬프트에 예로 적힌 동입니다"
    found = by_gu(book.live(when, dong=dong))
    assert len(found) == 2, f"{dong}이(가) {len(found)}개 구에 있습니다"
    # 거래가 두 구에 적힌 단지 때문에 생긴 이름이면 둘째 구에 그 동이 정말 있는 것이 아니다.
    gus = {seq: set(by_gu(deals)) for seq, deals in grouped(book.every(dong=dong), lambda deal: deal.seq).items()}
    settled = by_gu(deal for deals in found.values() for deal in deals if len(gus[deal.seq]) == 1)
    assert len(settled) == 2, "거래가 두 구에 적힌 단지뿐인 구가 있습니다"
    assert all(len(deals) >= 10 for deals in settled.values()), "거래가 적은 구가 있습니다"
    return [(gu, len(deals)) for gu, deals in found.items()]


def in_its_parts(book: Book, when: str, dong: str) -> list[Deal]:
    """'물빛동'이라고 부르는 동의 거래. 자료에는 '물빛동1가', '물빛동2가'로만 적혀 있어야 한다."""
    places = {(deal.dong, deal.gu) for deal in book.every() if deal.dong.startswith(dong)}
    assert dong not in {name for name, _ in places}, f"자료에 이름이 꼭 {dong}인 동이 있습니다"
    places = {(name, gu) for name, gu in places if re.fullmatch(r"\d+가", name.removeprefix(dong))}
    assert len({gu for _, gu in places}) == 1, f"'N가'로 나뉜 {dong}이(가) 한 구에 있지 않습니다"
    deals = [deal for deal in book.live(when) if (deal.dong, deal.gu) in places]
    busy = [part for part, some in grouped(deals, lambda deal: deal.dong).items() if len(some) >= 10]
    assert len(busy) >= 2, f"거래가 넉넉한 '가'가 {len(busy)}곳입니다"
    return deals


@reads("I02", DONG, " 아파트 매매는 ", SPAN, r"에? 모두 몇 건 있었나요\?")
def _(book: Book, dong: str, when: str) -> list[Row]:
    return [(len(in_its_parts(book, when, dong)),)]


@reads("I03", SPAN, r"에? ", DONG, r"에서 가장 비싸게 거래된 아파트의 금액은 몇 만원인가요\?")
def _(book: Book, when: str, dong: str) -> list[Row]:
    return [(max(amounts(in_its_parts(book, when, dong))),)]


def names_in(book: Book, gu: str, dong: str) -> dict[str, str]:
    """그 동의 단지 번호와 단지명."""
    return {deal.seq: deal.name for deal in book.every(gu=gu, dong=dong)}


def one_spelling(name: str) -> str:
    """브랜드와 영문 약어를 한 가지 표기로 모은 단지명."""
    for spelled, meant in (
        (r"(?:e|이)-?편한세상", "[이편한세상]"),
        (r"I[-']?PARK|아이파크", "[아이파크]"),
        (r"SKVIEW|SK뷰|에스케이뷰", "[에스케이]뷰"),
        (r"SK(?![A-Za-z])|에스케이", "[에스케이]"),
        *((r"KCC|케이씨씨", "[케이씨씨]"), (r"LG|엘지", "[엘지]"), (r"GS(?![A-Za-z])|지에스", "[지에스]")),
        *((r"DMC|디엠씨", "[디엠씨]"), (r"LH|엘에이치", "[엘에이치]")),
    ):
        name = re.sub(spelled, meant, name)
    return name.replace(" ", "")


def not_the_place(names: dict[str, str], dong: str, seq: str, asked: str) -> None:
    """동 이름을 떼고 표기를 모으면 이름이 같아지는 다른 단지가 없어야 한다."""

    def heard(name: str) -> str:
        place = dong.split("동")[0]
        plain = re.sub(r"제|차|단지|아파트", "", one_spelling(name))
        return plain.removeprefix(f"{place}동").removeprefix(place)

    same = [name for other, name in names.items() if other != seq and heard(name) == heard(asked)]
    assert not same, f"동 이름을 떼면 같은 이름의 단지가 있습니다: {same}"


def the_one(book: Book, gu: str, dong: str, asked: str, normal: Callable[[str], str]) -> str:
    """고쳐 적으면 asked와 같아지는 단지명을 쓰는 단지 하나. 자료의 표기는 asked와 달라야 한다."""
    names = names_in(book, gu, dong)
    assert not [name for name in names.values() if asked in name], f"자료에 '{asked}'라고 적힌 단지가 있습니다"
    found = [seq for seq, name in names.items() if normal(name) == normal(asked)]
    assert len(found) == 1, f"'{asked}'로 부를 수 있는 단지가 {len(found)}곳입니다"
    not_the_place(names, dong, found[0], asked)
    assert dong != "대치동" and names[found[0]].removesuffix("아파트") not in ("은마", "현대"), "프롬프트의 예입니다"
    return found[0]


def no_other(book: Book, gu: str, dong: str, seq: str, pattern: str) -> None:
    others = [name for other, name in names_in(book, gu, dong).items() if other != seq and re.search(pattern, name)]
    assert not others, f"다른 단지도 가리킬 수 있습니다: {others}"


def deals_in(book: Book, when: str, gu: str, dong: str, seq: str) -> list[Deal]:
    return [deal for deal in book.live(when, gu, dong) if deal.seq == seq]


@reads("I04", GU, " ", DONG, " ", APT, " 단지의 ", WHEN, r" 평균 거래금액은 몇 만원인가요\?", WHOLE)
def _(book: Book, gu: str, dong: str, apt: str, when: str) -> list[Row]:
    seq = the_one(book, gu, dong, apt, lambda name: name.replace(" ", ""))
    no_other(book, gu, dong, seq, "".join(f"(?=.*{word})" for word in apt.split()))
    return [(mean(amounts(deals_in(book, when, gu, dong, seq))),)]


@reads(
    "I05",
    *(GU, " ", DONG, " ", APT, "는 ", WHEN, r"에 몇 건 거래됐고, 평균 거래금액은 몇 만원인가요\? "),
    r"평균은 정수로 반올림하고, 두 값을 한 행에 적어 주세요\.",
)
def _(book: Book, gu: str, dong: str, apt: str, when: str) -> list[Row]:
    base, number = re.fullmatch(r"(.+) 제?(\d+)(?:차|단지)", apt).groups()
    seq = the_one(book, gu, dong, apt, lambda name: re.sub(r"[ 제차]|단지", "", name))
    no_other(book, gu, dong, seq, rf"{base}(?:.*\D)?{number}(?!\d)")
    siblings = {
        other
        for other, name in names_in(book, gu, dong).items()
        if other != seq and re.fullmatch(rf"{base} ?\d+(?:차|단지)?", name) and deals_in(book, when, gu, dong, other)
    }
    assert siblings, "번호만 다른 단지가 없습니다"
    found = amounts(deals_in(book, when, gu, dong, seq))
    return [(len(found), mean(found))]


@reads(
    "I06",
    *(WHEN, "에 ", GU, " ", DONG, " ", APT, "에서 거래된 가장 낮은 금액과 가장 높은 금액은 각각 몇 만원인가요"),
    r"\? 두 값을 한 행에 적어 주세요\.",
)
def _(book: Book, when: str, gu: str, dong: str, apt: str) -> list[Row]:
    names = names_in(book, gu, dong)
    assert apt not in names.values(), f"자료에 '{apt}'라고 적힌 단지가 있습니다"
    word = apt.removesuffix("아파트")
    found = [seq for seq, name in names.items() if word in name]
    assert len(found) == 1, f"'{word}'이(가) 든 단지가 {len(found)}곳입니다"
    assert names[found[0]] in (word, f"{word}아파트"), names[found[0]]
    not_the_place(names, dong, found[0], apt)
    assert word != "현대" and dong != "대치동", "프롬프트의 예입니다"
    prices = amounts(deals_in(book, when, gu, dong, found[0]))
    assert min(prices) < max(prices), "금액이 하나뿐입니다"
    return [(min(prices), max(prices))]


@reads("I07", SPAN, r"에? ", GU, " ", DONG, " ", APT, r" 단지에서 나온 가장 높은 거래금액은 몇 만원인가요\?")
def _(book: Book, when: str, gu: str, dong: str, apt: str) -> list[Row]:
    seq = the_one(book, gu, dong, apt, one_spelling)
    others = [name for other, name in names_in(book, gu, dong).items() if other != seq]
    assert not [name for name in others if one_spelling(apt) in one_spelling(name)], "다른 단지도 가리킬 수 있습니다"
    return [(max(amounts(deals_in(book, when, gu, dong, seq))),)]


@reads(
    "I08",
    WHEN,
    r" (?P<short>[가-힣]+) ",
    DONG,
    r" 전용 (?P<size>\d+)㎡ 아파트의 거래금액 중앙값은 몇 만원인가요\?",
    WHOLE,
)
def _(book: Book, when: str, short: str, dong: str, size: str) -> list[Row]:
    gu = f"{short}구"
    assert gu in REGIONS and len(short) > 1, short
    assert dong != "대치동", "프롬프트의 예입니다"
    dongs = {deal.dong for deal in book.every(gu=gu)}
    assert [name for name in dongs if name.startswith(dong)] == [dong], "여러 동을 가리킬 수 있습니다"
    return [(middle(amounts([deal for deal in book.live(when, gu, dong) if int(deal.area) == int(size)])),)]


def first_and_last_day(span: str) -> tuple[date, date]:
    """'24.03~24.08', "'23.11월~'24.2월", '23년 11월~24년 2월', '2023.11~2024.2'의 첫날과 마지막 날."""
    y1, m1, y2, m2 = (int(number) for number in re.findall(r"\d+", span))
    after = date(y2 % 100 + 2000 + m2 // 12, m2 % 12 + 1, 1)
    return date(y1 % 100 + 2000, m1, 1), after - timedelta(days=1)


SHORT = r"(?:'?\d\d\.\d\d?월?|\d{4}\.\d\d?|\d\d년 \d\d?월)"


@reads("I09", f"(?P<span>{SHORT}~{SHORT}) ", GU, r" 아파트 매매는 모두 몇 건인가요\?")
def _(book: Book, span: str, gu: str) -> list[Row]:
    first, last = first_and_last_day(span)
    assert date(2020, 1, 1) <= first < last <= date(2026, 10, 31), span
    return [(sum(first <= deal.day <= last for deal in book.live(gu=gu)),)]


@reads("I10", WHEN, r"에 강남 3구에서 거래된 아파트의 거래금액을 모두 더하면 몇 억원인가요\?", WHOLE)
def _(book: Book, when: str) -> list[Row]:
    deals = [deal for gu in ("강남구", "서초구", "송파구") for deal in book.live(when, gu)]
    return [(Decimal(sum(amounts(deals))) / 10_000,)]


FIRST_LETTERS = {
    "노도강": ("노원구", "도봉구", "강북구"),
    "마용성": ("마포구", "용산구", "성동구"),
    "금관구": ("금천구", "관악구", "구로구"),
}


@reads(
    "I11",
    *(WHEN, r" (?P<called>[가-힣]{3}) 아파트의 평균 거래금액을 구별로 알려 주세요\. "),
    r"평균이 높은 구부터 순서대로, 구 이름과 평균\(만원, 정수로 반올림\)을 적어 주세요\.",
)
def _(book: Book, when: str, called: str) -> list[Row]:
    means = [(gu, mean(amounts(book.live(when, gu)))) for gu in FIRST_LETTERS[called]]
    assert len({round(value) for _, value in means}) == 3, "평균이 같은 구가 있습니다"
    return sorted(means, key=lambda pair: -pair[1])


@reads("I12", GU, " ", APT, "(?: 아파트)?는 ", WHEN, r"에 몇 건 거래됐나요\?")
def _(book: Book, gu: str, apt: str, when: str) -> list[Row]:
    word = apt.removesuffix("아파트")
    assert word not in ("현대", "은마"), "프롬프트의 예입니다"
    named = {deal.seq: (deal.dong, deal.name) for deal in book.every(gu=gu) if word in deal.name.replace(" ", "")}
    assert {name for _, name in named.values()} == {apt}, "그 말이 든 다른 이름의 단지가 있습니다"
    assert len(named) > 1, "단지가 하나뿐입니다"
    assert len({dong for dong, _ in named.values()}) == len(named), "같은 동에 있는 단지들입니다"
    live = Counter(deal.seq for deal in book.live(when, gu))
    assert all(live[seq] for seq in named), "그해에 거래가 없는 단지가 있습니다"
    return [(f"{named[seq][0]} {apt}", live[seq]) for seq in sorted(named)]


PRICE_WORDS = ("원대에", " 5천 이상에", " 5,000 이하로")


@reads(
    "I13",
    *(WHEN, "에 ", GU, rf"에서 (?P<eok>\d+)억(?P<kind>{'|'.join(PRICE_WORDS)}) 거래된 아파트는 몇 건인가요\?"),
)
def _(book: Book, when: str, gu: str, eok: str, kind: str) -> list[Row]:
    low, half = int(eok) * 10_000, int(eok) * 10_000 + 5_000
    assert int(eok) % 10, "'10억원대'는 읽는 법이 갈립니다"
    prices = amounts(book.live(when, gu))
    assert (low + 10_000 if kind == "원대에" else half) in prices, "경계의 금액인 거래가 없습니다"
    fits = {
        "원대에": lambda price: low <= price < low + 10_000,
        " 5천 이상에": lambda price: price >= half,
        " 5,000 이하로": lambda price: price <= half,
    }[kind]
    return [(sum(map(fits, prices)),)]


@reads(
    "I14",
    *(WHEN, " ", GU, r" 아파트 매매 가운데 전용면적이 (?P<low>\d+)평 이상 (?P<high>\d+)평 미만인 거래는 몇 %인가요\?"),
    TENTH,
)
def _(book: Book, when: str, gu: str, low: str, high: str) -> list[Row]:
    deals = book.live(when, gu)
    fits = [int(low) <= deal.area / Decimal("3.3058") < int(high) for deal in deals]
    return [(percent(sum(fits), len(fits)),)]


def test_every_template_of_this_kind_has_a_reader() -> None:
    assert set(TEMPLATES) == set(READERS) == {f"I{n:02d}" for n in range(1, 15)}


def test_answers_match_a_recount_without_sql(city: City) -> None:
    assert [line for question in city.questions.values() for line in differences(question, city.book)] == []


def test_recount_notices_a_wrong_answer(city: City) -> None:
    for question in city.questions.values():
        first = question.rows[0]
        at = next(i for i, value in enumerate(first) if not isinstance(value, str))
        wrong = ((*first[:at], first[at] + 1, *first[at + 1 :]), *question.rows[1:])
        assert differences(replace(question, rows=wrong), city.book), question.id


def test_other_seeds_also_match_the_recount(city: City) -> None:
    on_the_line = Counter(dict.fromkeys(("첫날", "끝 달", "아래 평", "위 평", *PRICE_WORDS), 0))
    asked: dict[str, set[str]] = {template_id: set() for template_id in TEMPLATES}
    for template_id, template in TEMPLATES.items():
        for n in range(18 if template_id == "I13" else 6):
            question = draw_question(template, f"다른 seed {n}", city.pool, city.tool).question
            assert differences(question, city.book) == [], (template_id, n)
            asked[template_id].add(question.question)
            found = READERS[template_id][0].fullmatch(question.question)
            # 경계에 딱 걸린 거래가 든 값도 있어야 한다. 없으면 '이상'을 '초과'로 잘못 적어도 드러나지 않는다.
            if template_id == "I09":
                first, last = first_and_last_day(found["span"])
                days = {deal.day for deal in city.book.live(gu=found["gu"])}
                on_the_line["첫날"] += first in days
                on_the_line["끝 달"] += any((day.year, day.month) == (last.year, last.month) for day in days)
            if template_id == "I13":
                on_the_line[found["kind"]] += 1
            if template_id == "I14":
                areas = {deal.area for deal in city.book.live(found["when"], found["gu"])}
                edges = {"25": "82.645", "30": "99.174", "40": "132.232"}
                for end, side in (("low", "아래 평"), ("high", "위 평")):
                    on_the_line[side] += Decimal(edges.get(found[end], "0")) in areas
    assert all(on_the_line.values()), on_the_line
    assert all(len(texts) > 1 for texts in asked.values()), {i: len(texts) for i, texts in asked.items()}


def test_recount_notices_a_value_where_the_situation_does_not_happen(city: City) -> None:
    def complaint(template_id: str, text: str) -> str:
        return differences(replace(city.questions[template_id], question=text), city.book)[0]

    assert "프롬프트에 예로 적힌" in complaint("I01", "2024년에 신사동에서 거래된 아파트는 몇 건인가요?")
    assert "1개 구에 있습니다" in complaint("I01", "2024년에 솔동에서 거래된 아파트는 몇 건인가요?")
    assert "두 구에 적힌 단지뿐인" in complaint("I01", "2024년에 걸친동에서 거래된 아파트는 몇 건인가요?")
    number_of = "{} 아파트 매매는 2024년에 모두 몇 건 있었나요?"
    assert "꼭 샘터동인 동이" in complaint("I02", number_of.format("샘터동"))
    assert "한 구에 있지 않습니다" in complaint("I02", number_of.format("갈림동"))
    assert "'가'가 1곳" in complaint("I02", number_of.format("외딴동"))
    mean_of = "노원구 가상동 '{}' 단지의 2024년 평균 거래금액은 몇 만원인가요? 정수로 반올림해 주세요."
    assert "다른 단지도 가리킬" in complaint("I04", mean_of.format("가상 자이"))
    assert "라고 적힌 단지가 있습니다" in complaint("I04", mean_of.format("래미안하늘"))
    assert "부를 수 있는 단지가 0곳" in complaint("I04", mean_of.format("래미안 구름"))
    assert "동 이름을 떼면 같은 이름의 단지" in complaint("I04", mean_of.format("가상 한양"))
    both = (
        "노원구 가상동 '{}'는 2024년에 몇 건 거래됐고, 평균 거래금액은 몇 만원인가요? 평균은 정수로 반올림하고, 두 값을 한 "
        "행에 적어 주세요."
    )
    assert "부를 수 있는 단지가 2곳" in complaint("I05", both.format("보람 제3차"))
    assert "동 이름을 떼면 같은 이름의 단지" in complaint("I05", both.format("가상우성 2차"))
    assert "번호만 다른 단지가 없습니다" in complaint("I05", both.format("삼익 제3차"))
    assert "그 말이 든 다른 이름의 단지" in complaint("I12", "노원구 '보람3' 아파트는 2024년에 몇 건 거래됐나요?")
    assert "읽는 법이 갈립니다" in complaint("I13", "2024년에 노원구에서 10억원대에 거래된 아파트는 몇 건인가요?")


# 단지명을 다르게 적는 함수


@pytest.mark.parametrize(
    ("name", "dong", "called"),
    [
        ("래미안가상파크", "가상동", "래미안 가상 파크"),
        ("가상자이르네", "가상동2가", "가상 자이르네"),
        ("가상동현대", "가상동", "가상동 현대"),
        ("가상동아아파트", "가상동", "가상 동아 아파트"),
        ("가상동부센트레빌", "가상동", "가상 동부 센트레빌"),
        ("솔동우성", "솔동", "솔동 우성"),
        ("하늘신동아", "가상동", "하늘 신동아"),
        ("가상동아이파크", "가상동", None),  # '가상동 아이파크'인지 '가상 동아 이파크'인지 글자만으로 가를 수 없다
        ("가상동아파트", "가상동", None),
        ("대림우성", "대림동", None),  # 동 이름이 건설사 이름과 같다
        ("가상타운", "가상동", None),  # 브랜드가 없다
        ("래미안솔", "가상동", None),  # 한 글자가 떨어진다
        ("가상자이2차", "가상동", None),
        ("래미안 가상", "가상동", None),
    ],
)
def test_names_are_spaced_at_the_place_and_the_brand(name: str, dong: str, called: str | None) -> None:
    assert i_wording.spaced(name, dong) == called


@pytest.mark.parametrize(
    ("name", "called"),
    [
        ("한신2차", "한신 제2차"),
        ("우성2", "우성 2차"),
        ("가상우성12", "가상우성 12차"),
        ("가상주공3", "가상주공 3단지"),
        ("은하수7단지", "은하수 7단지"),
        ("보람3", None),  # 차수인지 단지 번호인지 알 수 없다
        ("가1차", None),
        ("우성123", None),
        ("우성", None),
    ],
)
def test_numbers_are_written_another_way(name: str, called: str | None) -> None:
    assert i_wording.renumbered(name, "가상동") == called


@pytest.mark.parametrize(
    ("called", "name", "same"),
    [
        ("우성 2차", "우성2", True),
        ("우성 제2차", "우성2차", True),
        ("우성 2차", "가상우성2", True),
        ("우성 2차", "우성2차(201동)", True),
        ("우성 2차", "우성(2차)", True),
        ("우성 2차", "우성12", False),
        ("우성 2차", "우성1", False),
        ("우성 2차", "한신2", False),
    ],
)
def test_a_number_points_to_every_name_that_has_it(called: str, name: str, same: bool) -> None:
    assert i_wording.same_number(called, name) is same


@pytest.mark.parametrize(
    ("name", "called"),
    [
        ("나루대림아파트", "나루대림"),
        ("우성", "우성아파트"),
        ("우성2차", "우성2차아파트"),
        ("가온타운", None),  # '타운아파트'라고는 부르지 않는다
        ("가아파트", None),
        ("가상동아파트", None),  # 떼면 동 이름처럼 보인다
        ("래미안 가상", None),
    ],
)
def test_the_word_apartment_is_added_or_dropped(name: str, called: str | None) -> None:
    assert i_wording.suffixed(name, "가상동") == called


@pytest.mark.parametrize(
    ("name", "called"),
    [
        ("e-편한세상보람", "e편한세상보람"),
        ("이-편한세상보람", "e편한세상보람"),
        ("이편한세상보람", "e편한세상보람"),
        ("e편한세상보람", "이편한세상보람"),
        ("가상IPARK", "가상아이파크"),
        ("I'PARK가상", "아이파크가상"),
        ("가상아이파크", "가상IPARK"),
        ("가상SKVIEW", "가상SK뷰"),
        ("가상에스케이뷰", "가상SK뷰"),
        ("가상SK뷰", "가상에스케이뷰"),
        ("가상SK", "가상에스케이"),
        ("디엠씨가상2차", "DMC가상2차"),
        ("하늘EGSoul", None),  # GS가 다른 낱말의 한가운데다
        ("DMC SK뷰", None),  # 브랜드가 둘이다
        ("DMCSK뷰", None),
        ("가온타운", None),
    ],
)
def test_brands_are_written_another_way(name: str, called: str | None) -> None:
    assert i_wording.rebranded(name, "가상동") == called


@pytest.mark.parametrize(
    ("name", "spelled"),
    [
        ("e-편한세상 보람", "e편한세상보람"),
        ("보람IPARK", "보람아이파크"),
        ("보람SKVIEW", "보람SK뷰"),
        ("보람에스케이", "보람SK"),
        ("보람UIPARK", "보람UIPARK"),  # 다른 영문 낱말의 일부는 브랜드가 아니다
        ("SKYVIEW보람", "SKYVIEW보람"),
    ],
)
def test_brands_are_brought_to_one_spelling(name: str, spelled: str) -> None:
    assert i_wording.one_spelling(name) == spelled


@pytest.mark.parametrize(
    ("name", "dong", "core"),
    [
        ("가상동 우성 제2차", "가상동", "우성2"),
        ("우성2", "가상동", "우성2"),
        ("가상우성아파트", "가상동2가", "우성"),
        ("솔우성2단지", "솔동", "우성2"),
        ("이-편한세상 보람", "가상동", "e편한세상보람"),
        ("보람가상", "가상동", "보람가상"),  # 뒤에 적은 동 이름은 이름의 일부로 본다
    ],
)
def test_names_that_sound_the_same_have_one_core(name: str, dong: str, core: str) -> None:
    assert i_wording.core_name(name, dong) == core


class Listing(Draw):
    """마지막으로 고른 목록 전체를 options에 적어 둔다."""

    options: Sequence[Any] = ()

    def pick[T](self, options: Sequence[T], *, what: str = "값") -> T:
        self.options = list(options)
        return super().pick(options, what=what)


WAYS = {
    "I04": (i_wording.spaced, i_wording.every_word_in),
    "I05": (i_wording.renumbered, i_wording.same_number),
    "I06": (i_wording.suffixed, i_wording.same_but_suffix),
    "I07": (i_wording.rebranded, i_wording.same_brand),
}


@pytest.mark.parametrize("template_id", WAYS)
def test_every_other_name_points_to_one_complex(city: City, template_id: str) -> None:
    # 뽑힌 몇 개가 아니라 고를 수 있는 이름을 모두 본다.
    _, reader = READERS[template_id]
    found = []
    for region in SEOUL_GU:
        d = Listing(city.pool, "시험", template_id, 0)
        try:
            i_wording.reworded(d, region.sgg_nm, year(2024), *WAYS[template_id])
        except Rejected:
            continue
        found += d.options
    assert len({apt.called for apt in found}) >= 5
    for apt in found:
        try:
            reader(city.book, gu=apt.gu, dong=apt.dong, apt=apt.called, when="2024년")
        except AssertionError as exc:
            # 번호만 다른 단지가 있어야 한다는 것은 틀이 needs로 건다.
            assert "번호만 다른 단지가 없습니다" in str(exc), apt
        assert len(deals_in(city.book, "2024년", apt.gu, apt.dong, apt.seq)) >= 10, apt
        assert re.fullmatch("[가-힣A-Za-z0-9 '-]+", apt.called), apt
    left_out = {
        "I04": {"가상 자이", "가상 한양", "경계 우성"},
        "I05": {"보람 제3차", "가상우성 2차", "우성 2차"},
        "I06": {"현대아파트", "가상한양아파트", "한양아파트", "경계우성아파트"},
        "I07": {"소담에스케이"},
    }
    assert not left_out[template_id] & {apt.called for apt in found}
    assert not [apt for apt in found if apt.dong == "대치동"]


def test_dong_names_in_two_gus_are_really_in_both(city: City) -> None:
    d = Listing(city.pool, "시험", "I01", 0)
    i_wording.dong_in_two_gus(d, FULL_YEARS)
    everywhere = {dong: set(by_gu(city.book.live("2020년부터 2025년까지", dong=dong))) for dong in d.options}
    assert everywhere
    assert all(len(gus) == 2 for gus in everywhere.values()), everywhere
    # 프롬프트의 예와, 거래가 두 구에 적힌 단지 때문에 생긴 이름은 자료에서 두 구에 있지만 쓰지 않는다.
    for dong in ("신사동", "가상동", "걸친동"):
        assert len(by_gu(city.book.live("2020년부터 2025년까지", dong=dong))) == 2, dong
        assert dong not in everywhere


@pytest.mark.parametrize("p", [FULL_YEARS, year(2022), year(2025)], ids=str)
def test_a_dong_in_parts_is_never_a_dong_of_its_own(city: City, p: Period) -> None:
    d = Listing(city.pool, "시험", "I02", 0)
    i_wording.dong_in_parts(d, p)
    assert dict(d.options) == {
        "꽃재동": "t.umd_nm IN ('꽃재동1가', '꽃재동4가')",
        "물빛동": "t.umd_nm IN ('물빛동1가', '물빛동2가', '물빛동3가')",
    }


def test_traps_about_dong_names_make_the_mistake_they_name(city: City) -> None:
    def most(groups: dict[str, list[Deal]]) -> str:
        return max(sorted(groups), key=lambda name: len(groups[name]))

    def mistakes(template_id: str, when: str, dong: str) -> dict[str, list[Row]]:
        if template_id == "I01":
            gus = by_gu(city.book.live(when, dong=dong))
            return {
                "두 구의 거래를 하나로 더함": [(dong, sum(len(deals) for deals in gus.values()))],
                "거래가 많은 구의 것만 셈": [(most(gus), len(gus[most(gus)]))],
                "해제된 거래를 넣음": [
                    (gu, len(deals)) for gu, deals in by_gu(city.book.every(when, dong=dong)).items()
                ],
            }
        parts = grouped(in_its_parts(city.book, when, dong), lambda deal: deal.dong)
        if template_id == "I03":
            return {"거래가 가장 많은 '가'에서만 찾음": [(max(amounts(parts[most(parts)])),)]}
        return {
            "이름이 꼭 같은 동만 찾음": [(0,)],
            "거래가 가장 많은 '가'만 셈": [(len(parts[most(parts)]),)],
            "해제된 거래를 넣음": [(sum(len(city.book.every(when, dong=part)) for part in parts),)],
        }

    for template_id in ("I01", "I02", "I03"):
        for n in range(4):
            question = draw_question(TEMPLATES[template_id], f"함정 {n}", city.pool, city.tool).question
            expected = mistakes(template_id, **READERS[template_id][0].fullmatch(question.question).groupdict())
            assert {trap.mistake for trap in question.traps} == set(expected)
            for trap in question.traps:
                answer = replace(question, rows=city.tool.run(trap.sql).rows)
                assert rows_differ(answer, expected[trap.mistake]) == [], f"{question.question} {trap.mistake}"


def test_every_shared_name_has_only_its_own_complexes(city: City) -> None:
    _, reader = READERS["I12"]
    found = set()
    for region in SEOUL_GU:
        for y in range(2020, 2026):
            d = Listing(city.pool, "시험", "I12", 0)
            try:
                i_wording.shared_name(d, region.sgg_nm, year(y))
            except Rejected:
                continue
            for name, n in d.options:
                assert len(reader(city.book, gu=region.sgg_nm, apt=name, when=f"{y}년")) == n
                found.add((region.sgg_nm, name))
    assert {name for _, name in found} == {"한신", "가상맨션"}
    assert not found & {("성북구", "은빛마을"), ("성북구", "샛별마을")}


class InOneGu(Draw):
    """구를 뽑지 않고 정해진 구를 쓴다."""

    only = ""

    def gu(self) -> str:
        return self.only


def filled(city: City, template_id: str, attempts: int, gu: str = "") -> Iterator[tuple[Draft, re.Match[str]]]:
    """버리는 규칙(settle)을 지나기 전의 문항들. 정답 SQL을 돌리지 않아 많이 볼 수 있다. gu를 적으면 그 구에서만 뽑는다."""
    pattern, _ = READERS[template_id]
    for attempt in range(attempts):
        d = (InOneGu if gu else Draw)(city.pool, "시험", template_id, attempt)
        d.only = gu
        try:
            draft = TEMPLATES[template_id].fill(d)
        except Rejected:
            continue
        found = pattern.fullmatch(draft.question)
        assert found, draft.question
        yield draft, found


def test_short_gu_names_are_not_confusing(city: City) -> None:
    assert list(filled(city, "I08", 20, "중구")) == []
    dongs = {gu: {found["dong"] for _, found in filled(city, "I08", 60, gu)} for gu in ("노원구", "송파구", "강남구")}
    assert all(len(names) >= 4 for names in dongs.values()), dongs
    assert "노원동" not in dongs["노원구"]  # '노원 노원동'은 어색하다
    assert "나루동" not in dongs["송파구"]  # '나루동2가'까지 뜻할 수 있다
    assert not dongs["강남구"] & {"신사동", "대치동"}


def test_the_need_for_a_sibling_agrees_with_the_recount(city: City) -> None:
    seen = Counter()
    for draft, found in filled(city, "I05", 60, "노원구"):
        ((_, need),) = draft.needs
        try:
            READERS["I05"][1](city.book, **found.groupdict())
        except AssertionError as exc:
            assert "번호만 다른 단지가 없습니다" in str(exc), draft.question
            assert city.pool.number(need) == 0, draft.question
            seen["없음"] += 1
        else:
            assert city.pool.number(need) > 0, draft.question
            seen["있음"] += 1
    assert min(seen["없음"], seen["있음"]) >= 5, seen


def test_a_price_band_is_never_ten(city: City) -> None:
    # '10억원대'는 11억원 미만으로도 20억원 미만으로도 읽힌다.
    assert {int(found["eok"]) for _, found in filled(city, "I13", 200)} == {*range(4, 10), *range(11, 20)}


def test_short_spans_mean_whole_months(city: City) -> None:
    kinds, over_new_year = set(), 0
    for attempt in range(200):
        try:
            label, p, short_by_a_month = i_wording.short_span(Draw(city.pool, "시험", "I09", attempt))
        except Rejected as exc:
            assert "자료의 기간" in str(exc)
            continue
        first, last = first_and_last_day(label)
        assert (p.start, p.end - timedelta(days=1)) == (first, last), label
        assert date(2020, 1, 1) <= first < last <= date(2026, 10, 31), label
        assert short_by_a_month.start == p.start
        assert short_by_a_month.end == last.replace(day=1), label
        assert 3 <= (last.year - first.year) * 12 + last.month - first.month + 1 <= 8, label
        kinds.add(re.sub(r"\d+", "0", label))
        over_new_year += first.year != last.year
    assert kinds == {"0.0~0.0", "'0.0월~'0.0월", "0년 0월~0년 0월"}
    assert over_new_year > 20


# 틀의 성질

# 이 종류가 등록한 읽는 법
OWN_RULES = {
    *("같은 이름의 단지", "'N가'로 나뉜 동 이름", "구를 뗀 구 이름", "줄여 쓴 날짜", "강남 3구", "구 묶음의 줄임말"),
    *("N억원대", "줄여 쓴 금액"),
}
# 틀마다 (해제 제외 말고 더 쓰는 규칙, 함정의 수, 열, 행의 수)
SHAPES = {
    "I01": ({DONG_IN_TWO_GUS}, 3, (TEXT, INT), {2}),
    "I02": ({"'N가'로 나뉜 동 이름"}, 3, (INT,), {1}),
    "I03": ({"'N가'로 나뉜 동 이름"}, 1, (INT,), {1}),
    "I04": ({FIND_APT}, 2, (real(0),), {1}),
    "I05": ({FIND_APT}, 2, (INT, real(0)), {1}),
    "I06": ({FIND_APT}, 1, (INT, INT), {1}),
    "I07": ({FIND_APT}, 1, (INT,), {1}),
    "I08": ({WHOLE_AREA, "구를 뗀 구 이름"}, 3, (real(0),), {1}),
    "I09": ({"줄여 쓴 날짜"}, 2, (INT,), {1}),
    "I10": ({"강남 3구"}, 2, (real(0),), {1}),
    "I11": ({"구 묶음의 줄임말"}, 2, (TEXT, real(0)), {3}),
    "I12": ({FIND_APT, "같은 이름의 단지"}, 2, (LABEL, INT), {2, 3, 4, 5}),
    "I14": ({PYEONG}, 2, (real(1),), {1}),
}


def test_status_rules_traps_and_columns_of_the_templates(city: City) -> None:
    for template_id, question in city.questions.items():
        # 금액을 말로 적은 틀은 적은 꼴에 따라 읽는 법이 다르다.
        price = "N억원대" if "억원대" in question.question else "줄여 쓴 금액"
        rules, traps, columns, rows = SHAPES.get(template_id, ({price}, 2, (INT,), {1}))
        assert question.id == template_id
        assert question.category == "흔들리는 표기와 여러 뜻"
        assert question.status is Status.ANSWERED
        assert question.rules[0] == LIVE_ONLY
        assert set(question.rules[1:]) == rules, template_id
        assert set(question.rules) <= set(RULE_MEANINGS)
        assert len({trap.mistake for trap in question.traps}) == len(question.traps) == traps, template_id
        assert tuple((column.kind, column.digits) for column in question.columns) == columns, template_id
        assert len(question.rows) in rows, template_id
        # 행의 순서를 질문이 말해 줄 수 없는 것은 구나 단지로 나눠 답하는 표뿐이다.
        assert (question.row_order is RowOrder.ANY) == (template_id in {"I01", "I12"}), template_id


def test_digits_are_said_by_the_question(city: City) -> None:
    for template_id, question in city.questions.items():
        digits = [column.digits for column in question.columns if column.kind is Kind.REAL]
        said = {"정수로 반올림": 0, "소수 첫째 자리까지 반올림": 1}
        assert digits == [value for words, value in said.items() if words in question.question], template_id


def test_questions_do_not_say_how_to_read_them(city: City) -> None:
    # 읽는 법을 질문이 말해 주면 그 표기를 재는 문항이 아니다.
    said = {
        DONG_IN_TWO_GUS: r"구별|두 구|나눠|나누어|각각|[가-힣]구 ",
        FIND_APT: r"표기|띄어|이름이 같은|단지명",
        "같은 이름의 단지": r"단지별|나눠|나누어|각각|여러|모든|합쳐",
        "'N가'로 나뉜 동 이름": r"\d가|'가'|나뉜|나눠|나누어|각각|합쳐",
        "구를 뗀 구 이름": r"[가-힣]구 ",
        "줄여 쓴 날짜": r"까지|부터|말일|포함",
        "강남 3구": r"강남구|서초|송파",
        "구 묶음의 줄임말": "|".join(REGIONS),
        "N억원대": r"이상|미만|이하",
        "줄여 쓴 금액": r"만원|5천만",
        PYEONG: r"3\.3|㎡",
    }
    assert set(said) == (OWN_RULES | {DONG_IN_TWO_GUS, FIND_APT, PYEONG})
    for template_id, question in city.questions.items():
        for rule in set(question.rules) & set(said):
            assert not re.search(said[rule], question.question), (template_id, rule)


def test_the_kind_registers_the_idioms_it_leans_on() -> None:
    assert OWN_RULES <= set(RULE_MEANINGS)
    assert {called: tuple(gus) for called, gus, *_ in i_wording.NICKNAMES} == FIRST_LETTERS
    for names, meaning in (
        (FIRST_LETTERS["노도강"] + FIRST_LETTERS["마용성"] + FIRST_LETTERS["금관구"], "구 묶음의 줄임말"),
        (("강남구", "서초구", "송파구"), "강남 3구"),
    ):
        assert all(gu in RULE_MEANINGS[meaning] for gu in names)
        assert set(names) <= set(REGIONS)


def test_sql_has_nothing_that_changes_between_databases(city: City) -> None:
    for template_id, question in city.questions.items():
        for sql in (question.sql, *(trap.sql for trap in question.traps)):
            assert sql is not None
            assert "trade_id" not in sql, template_id
            assert "interval" not in sql.lower(), template_id
        if len(question.rows) > 1:
            assert "ORDER BY" in question.sql, template_id


def test_medians_are_numeric(city: City) -> None:
    assert "::numeric" in city.questions["I08"].sql
