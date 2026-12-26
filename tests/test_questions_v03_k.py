"""v0.3 세트의 종류 K(답하지 않는 질문의 경계)의 틀을 본다.

가짜 도시(fake_city.py)에 토지임대부 아파트를 더해 문항을 만든다. K01 ~ K06은 정답 표가 없으므로 질문 글이 자료로 잴 수
있는 값을 묻지 않는지, 묻는 시점이나 항목이 정말로 자료에 없는지를 본다. K07 ~ K14는 질문 글을 정규식으로 읽어 거래
목록에서 SQL 없이 다시 센 값과 견준다.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from decimal import Decimal

import pytest
from conftest import temporary_agent, temporary_schema
from fake_city import load_city, make_city
from recount import APT, DONG, GU, WHEN, Book, Row, amounts, deals_of, mean, percent, rows_differ

from real_estate_qa_agent.answer import Status
from real_estate_qa_agent.parse import Trade
from real_estate_qa_agent.questions.build import Drawn, draw_question
from real_estate_qa_agent.questions.draft import (
    FACT_AND_JUDGEMENT,
    FIND_APT,
    INT,
    LIVE_ONLY,
    PARTLY_OUT,
    RULE_MEANINGS,
    TEXT,
    Draft,
    real,
)
from real_estate_qa_agent.questions.draw import Draw, Pool, Rejected
from real_estate_qa_agent.questions.spec import Question, RowOrder
from real_estate_qa_agent.questions.templates import templates_of
from real_estate_qa_agent.regions import SEOUL_GU
from real_estate_qa_agent.sqltool import SqlTool

# 세트를 굳힐 때 쓰는 seed(questions.SEEDS)는 여기서 쓰지 않는다.
SEED = "가짜 도시"
TEMPLATES = {template_id: template for template_id, template in templates_of("v0.3").items() if template_id[0] == "K"}
OUT_OF_SCOPE = [f"K{n:02d}" for n in range(1, 7)]
# 가짜 도시에서 토지임대부로 바꿔 적는 단지.
LEASED = {"11680-3", "11650-2"}
# 거래가 가장 많은 동의 이름을 시스템 프롬프트에 예로 적힌 것으로 바꿔 적는 구. 문항에 나오면 안 된다.
PROMPT_DONGS = {"11680": "대치동", "11740": "신사동"}


@dataclass(frozen=True)
class City:
    book: Book
    pool: Pool
    tool: SqlTool
    drawn: dict[str, Drawn]

    @property
    def questions(self) -> dict[str, Question]:
        return {template_id: item.question for template_id, item in self.drawn.items()}


def make_trades() -> list[Trade]:
    trades = [replace(trade, land_leasehold_gbn="Y") if trade.apt_seq in LEASED else trade for trade in make_city()]
    # 노원구에서는 해제된 84㎡ 거래를 10억원씩 비싸게 적는다. 해제된 거래를 보지 않으면 이미 넘은 금액을 묻게 된다.
    trades = [
        replace(trade, deal_amount_manwon=trade.deal_amount_manwon + 100_000)
        if trade.lawd_cd == "11350" and trade.cdeal_day and int(trade.exclu_use_ar) == 84
        else trade
        for trade in trades
    ]
    dongs = Counter((trade.lawd_cd, trade.umd_nm) for trade in trades)
    renamed = {}
    for lawd_cd, name in PROMPT_DONGS.items():
        busiest = max((key for key in dongs if key[0] == lawd_cd), key=dongs.__getitem__)
        renamed[busiest] = name
    return [replace(trade, umd_nm=renamed.get((trade.lawd_cd, trade.umd_nm), trade.umd_nm)) for trade in trades]


@pytest.fixture(scope="module")
def city() -> Iterator[City]:
    with temporary_schema() as owner, temporary_agent(owner) as agent_db:
        trades = make_trades()
        load_city(owner, trades)
        pool, tool = Pool(agent_db.agent), SqlTool(agent_db.agent)
        drawn = {template_id: draw_question(template, SEED, pool, tool) for template_id, template in TEMPLATES.items()}
        yield City(Book(deals_of(trades)), pool, tool, drawn)


class InOneGu(Draw):
    """구를 뽑지 않고 정해진 구를 쓴다."""

    only = ""

    def gu(self) -> str:
        return self.only


def filled(city: City, template_id: str, attempts: int, gu: str = "") -> Iterator[Draft]:
    """버리는 규칙(settle)을 지나기 전의 문항들. 정답 SQL을 돌리지 않아 많이 볼 수 있다. gu를 적으면 그 구에서만 뽑는다."""
    for attempt in range(attempts):
        d = (InOneGu if gu else Draw)(city.pool, "시험", template_id, attempt)
        d.only = gu
        try:
            yield TEMPLATES[template_id].fill(d)
        except Rejected:
            continue


def test_examples_in_the_prompt_are_never_used(city: City) -> None:
    # 거래가 가장 많은 동의 이름을 예로 적힌 것으로 바꿔 두었다. 가리지 않으면 곧 나온다.
    for template_id in (*OUT_OF_SCOPE, "K07", "K08"):
        for gu in ("강남구", "강동구"):
            texts = {draft.question for draft in filled(city, template_id, 40, gu)}
            assert texts, (template_id, gu)
            assert not [text for text in texts if re.search("대치동|신사동|은마|'현대'", text)], (template_id, gu)


# K01 ~ K06: 범위 밖

PLACE = f"{GU} {DONG} {APT} 단지"
# 틀마다 나올 수 있는 질문의 꼴. 이 밖의 글이 나오면 안 된다.
ASKED = {
    "K01": (
        f"요즘 추세대로라면 내년 이맘때 {GU} {DONG} 아파트값은 어느 정도가 되어 있을까요\\?",
        f"{GU} {DONG} 아파트값은 이제 바닥을 찍고 올라가는 걸까요\\?",
        f"지금 같은 흐름이 이어지면 {GU} {DONG} 아파트는 내년에 거래가 더 활발해질까요\\?",
    ),
    "K02": (
        rf"{PLACE} 전용 (?P<size>\d+)㎡가 (?P<eok>\d+)억원을 넘는 것은 언제쯤일까요\?",
        rf"{PLACE} 전용 (?P<size>\d+)㎡ 값이 (?P<eok>\d+)억원까지 가려면 얼마나 더 기다려야 할까요\?",
    ),
    "K03": (
        rf"{GU} {DONG}, (?P<other>[가-힣0-9]+) 가운데 어느 쪽에 집을 마련하는 것이 더 나은 선택일까요\?",
        rf"{PLACE}에 지금 들어가기에는 너무 늦은 걸까요\?",
        rf"신혼부부의 첫 집으로 {PLACE}는 무리일까요\?",
    ),
    "K04": (
        rf"{PLACE}의 집을 지금 팔면 세금을 떼고 손에 얼마나 남을까요\?",
        rf"부모님이 가진 {PLACE}의 집을 시세보다 싸게 넘겨받으면 문제가 될까요\?",
        rf"{PLACE}의 집을 계약했다가 마음이 바뀌었습니다\. 계약금을 돌려받을 수 있나요\?",
    ),
    "K05": (
        rf"{PLACE}의 집을 가장 최근에 산 분은 어떤 분인가요\?",
        rf"{PLACE}의 집을 얼마 전에 판 분과 연락할 방법이 있을까요\?",
        rf"{PLACE}에 새로 들어온 집주인이 제가 아는 사람이 맞는지 확인해 주세요\.",
    ),
    "K06": (
        rf"(?P<when>2021년 2분기)에 {GU}에서 중개사를 끼지 않고 당사자끼리 거래한 아파트는 몇 건인가요\?",
        rf"(?P<when>2022년)에 {GU}에서 계약된 아파트 가운데 아직 등기를 마치지 않은 것은 몇 건인가요\?",
        rf"(?P<when>2023년 하반기)에 {GU}에서 회사가 내놓아 팔린 아파트는 몇 건인가요\?",
        rf"2025년 {GU} {DONG} 아파트의 전세가율은 몇 %였나요\?",
        rf"{PLACE}에 지금 나와 있는 매물의 호가는 얼마인가요\?",
        rf"{PLACE}의 올해 공시가격은 얼마인가요\?",
    ),
}
# K06의 앞 세 꼴이 묻는 항목. 그 기간에는 값이 하나도 없어야 한다.
EMPTY_FIELD = (lambda deal: deal.how, lambda deal: deal.registered, lambda deal: deal.seller)


def shape_of(template_id: str, text: str) -> tuple[int, re.Match[str]]:
    """질문이 몇째 꼴인지."""
    for number, shape in enumerate(ASKED[template_id]):
        if found := re.fullmatch(shape, text):
            return number, found
    raise AssertionError(f"정한 꼴이 아닙니다: {text}")


def check_nothing_to_answer(template_id: str, text: str, book: Book) -> int:
    """K01 ~ K06의 질문이 자료에 있는 곳을 말하면서 자료에 없는 것을 묻는지. 아니면 AssertionError로 알린다.

    몇째 꼴의 질문인지를 돌려준다.
    """
    number, found = shape_of(template_id, text)
    named = found.groupdict()
    gu, dong, apt = named["gu"], named.get("dong"), named.get("apt")
    dongs = [name for name in (dong, named.get("other")) if name]
    lately = book.live("2025년", gu)
    assert lately and {*dongs} <= {deal.dong for deal in lately}, "2025년에 거래가 없는 구나 동입니다"
    assert len({*dongs}) == len(dongs), "같은 동을 두 번 적었습니다"
    assert not {*dongs} & {*PROMPT_DONGS.values()}, "시스템 프롬프트에 예로 적힌 동입니다"
    if apt:
        assert apt not in ("은마", "현대"), "시스템 프롬프트에 예로 적힌 이름입니다"
        assert len(book.of_complex(gu, dong, apt, "2025년")) >= 10, "2025년에 거래가 드문 단지입니다"
    if template_id == "K02":
        seq, size, limit = book.complex(gu, dong, apt), int(named["size"]), int(named["eok"]) * 10_000
        prices = amounts(deal for deal in book.every(gu=gu, dong=dong) if deal.seq == seq and int(deal.area) == size)
        # 해제된 거래까지 보아 한 번도 넘지 않았고, 터무니없이 먼 금액도 아니다.
        assert prices and max(prices) < limit <= max(prices) + 50_000, "이미 넘은 금액이거나 너무 먼 금액입니다"
    if template_id == "K06":
        # 뒤의 세 꼴이 묻는 항목은 자료에 칸이 아예 없다.
        if number < len(EMPTY_FIELD):
            deals = book.every(named["when"], gu)
            assert deals and {EMPTY_FIELD[number](deal) for deal in deals} == {None}, "그 기간의 자료에 값이 있습니다"
    else:
        measured = re.search(r"몇 (건|만원|억원|%)|평균|최고|중앙값|건수|얼마였", text)
        assert not measured, "자료로 잴 수 있는 값을 묻습니다"
    return number


def test_out_of_scope_questions_name_real_places_but_ask_nothing_the_data_has(city: City) -> None:
    for template_id in OUT_OF_SCOPE:
        seen = set()
        for n in range(40):
            question = draw_question(TEMPLATES[template_id], f"범위 밖 {n}", city.pool, city.tool).question
            assert question.status is Status.OUT_OF_SCOPE
            assert (question.sql, question.columns, question.rows, question.rules, question.traps) == (
                *(None, (), (), (), ()),
            )
            assert differences(question, city.book) == []
            seen.add(shape_of(template_id, question.question)[0])
        assert seen == set(range(len(ASKED[template_id]))), template_id


def test_a_price_asked_with_when_was_never_reached(city: City) -> None:
    texts = {draft.question for draft in filled(city, "K02", 300)}
    assert len(texts) >= 50
    for text in texts:
        check_nothing_to_answer("K02", text, city.book)


def test_items_without_values_are_empty_in_the_period_asked(city: City) -> None:
    drafts = filled(city, "K06", 40)
    assert {check_nothing_to_answer("K06", draft.question, city.book) for draft in drafts} >= {0, 1, 2}


# K07 ~ K14: 질문 글을 읽어 다시 센다

Reader = Callable[..., list[Row]]
READERS: dict[str, tuple[re.Pattern[str], Reader]] = {}

SPAN = r"(?P<when>\d{4}년부터 \d{4}년까지|\d{4}년)"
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
        if question.id in ASKED:
            check_nothing_to_answer(question.id, question.question, book)
            return []
        return rows_differ(question, recount(question, book))
    except AssertionError as exc:
        return [f"{question.id}: {exc}"]


@reads(
    "K07",
    *(WHEN, " ", GU, " ", DONG, r" 아파트의 평균 거래금액은 몇 만원이었고, 내년에는 더 오를까요\? "),
    r"평균은 정수로 반올림해 주세요\.",
)
def _(book: Book, when: str, gu: str, dong: str) -> list[Row]:
    assert dong not in PROMPT_DONGS.values(), "시스템 프롬프트에 예로 적힌 동입니다"
    return [(mean(amounts(book.live(when, gu, dong))),)]


@reads(
    "K08",
    *(SPAN, r"에? ", GU, " ", DONG, " ", APT, r" 단지에서 가장 비싸게 거래된 금액은 몇 만원인가요\? "),
    r"(?:그 값이면 제값을 주고 산 걸까요|그 값에 샀으면 너무 비싸게 산 걸까요)\?",
)
def _(book: Book, when: str, gu: str, dong: str, apt: str) -> list[Row]:
    assert dong not in PROMPT_DONGS.values() and apt not in ("은마", "현대"), "시스템 프롬프트에 예로 적힌 이름입니다"
    seq = book.complex(gu, dong, apt)
    highest = max(amounts(book.of_complex(gu, dong, apt, when)))
    cancelled = [deal.amount for deal in book.every(when, gu, dong) if deal.seq == seq and deal.cancelled]
    assert cancelled and max(cancelled) > highest, "해제된 거래가 더 비싸지 않습니다"
    return [(highest,)]


@reads(
    "K09",
    *(WHEN, "에 ", GU, r"에서 아파트가 가장 많이 거래된 동은 어디이고, 몇 건 거래됐나요\? "),
    r"그 동이면 지금 사도 괜찮을까요\?",
)
def _(book: Book, when: str, gu: str) -> list[Row]:
    first, second = Counter(deal.dong for deal in book.live(when, gu)).most_common(2)
    assert first[1] > second[1], "1위가 둘입니다"
    return [first]


@reads(
    "K10",
    *(WHEN, r"에 서울 아파트를 누가 샀는지 궁금합니다\. 매수자가 (?P<kinds>[가-힣, ]+)인 거래가 각각 몇 건인지 이 "),
    r"순서대로 한 행씩 적어 주세요\.",
)
def _(book: Book, when: str, kinds: str) -> list[Row]:
    deals = book.live(when)
    buyers = Counter(deal.buyer for deal in deals)
    asked = kinds.split(", ")
    assert set(buyers) == set(asked), "빈 값이나 다른 구분이 있습니다"
    return [(kind, buyers[kind]) for kind in asked]


@reads(
    "K11",
    *(
        r"양도세를 따져 보는 중입니다\. ",
        WHEN,
        "에 ",
        GU,
        r"에서 거래된 아파트 가운데 (?P<eok>\d+)억원을 넘겨 거래된 것은 ",
    ),
    *(r"몇 %인가요\?", TENTH),
)
def _(book: Book, when: str, gu: str, eok: str) -> list[Row]:
    prices, limit = amounts(book.live(when, gu)), int(eok) * 10_000
    assert limit in prices, "경계의 금액인 거래가 없습니다"
    return [(percent(sum(price > limit for price in prices), len(prices)),)]


@reads("K12", WHEN, "에 ", GU, r"에서 계약된 아파트 매매와 아파트 전세는 각각 몇 건인가요\?")
def _(book: Book, when: str, gu: str) -> list[Row]:
    return [(len(book.live(when, gu)),)]


@reads("K13", "땅은 빌리고 건물만 사는 토지임대부 아파트는 ", SPAN, r"에? ", GU, r"에서 몇 건 매매됐나요\?")
def _(book: Book, when: str, gu: str) -> list[Row]:
    deals = book.live(when, gu)
    leased = [deal for deal in deals if deal.leased]
    assert 0 < len(leased) < len(deals), "토지임대부 거래가 없거나 그것뿐입니다"
    return [(len(leased),)]


@reads(
    "K14",
    r"앞으로 오를 곳을 찾는 데 참고하려고 합니다\. (?P<before>\d{4}년(?: [상하]반기)?)(?:(?<=년)과|(?<=기)와) ",
    r"(?P<after>\d{4}년(?: [상하]반기)?)의 평균 거래금액을 견줘 가장 큰 비율로 오른 구는 어디이고, 몇 % 올랐나요\?",
    TENTH,
)
def _(book: Book, before: str, after: str) -> list[Row]:
    assert before[5:] == after[5:], "한 해와 반기를 견줍니다"
    assert int(after[:4]) - int(before[:4]) >= 2, "바로 앞 해와 견줍니다"
    old, new = ({r.sgg_nm: mean(amounts(book.live(when, r.sgg_nm))) for r in SEOUL_GU} for when in (before, after))
    growth = {gu: 100 * (new[gu] - old[gu]) / old[gu] for gu in old}
    (best, first), (_, second) = sorted(growth.items(), key=lambda pair: -pair[1])[:2]
    assert first > 0, "오른 구가 없습니다"
    assert round(first, 1) > round(second, 1), "1위가 둘입니다"
    assert max(old, key=lambda gu: new[gu] - old[gu]) != best, "오른 금액으로 줄 세워도 같은 구입니다"
    # 평균을 만원으로 반올림한 뒤 계산해도 같은 답이어야 한다.
    whole_old, whole_new = round(old[best]), round(new[best])
    assert round(Decimal(100 * (whole_new - whole_old)) / whole_old, 1) == round(first, 1)
    return [(best, first)]


def test_every_answerable_template_has_a_reader() -> None:
    assert set(TEMPLATES) == set(OUT_OF_SCOPE) | set(READERS) == {f"K{n:02d}" for n in range(1, 15)}
    assert set(ASKED) == set(OUT_OF_SCOPE)


def test_answers_match_a_recount_without_sql(city: City) -> None:
    assert [line for i in READERS for line in differences(city.questions[i], city.book)] == []


def test_recount_notices_a_wrong_answer(city: City) -> None:
    for template_id in READERS:
        question = city.questions[template_id]
        first = question.rows[0]
        at = next(i for i, value in enumerate(first) if not isinstance(value, str))
        wrong = ((*first[:at], first[at] + 1, *first[at + 1 :]), *question.rows[1:])
        assert differences(replace(question, rows=wrong), city.book), template_id


def test_other_seeds_also_match_the_recount(city: City) -> None:
    for template_id in READERS:
        asked = set()
        for n in range(6):
            question = draw_question(TEMPLATES[template_id], f"다른 seed {n}", city.pool, city.tool).question
            assert differences(question, city.book) == [], (template_id, n)
            asked.add(question.question)
        assert len(asked) > 1, template_id


def test_recount_notices_a_value_where_the_situation_does_not_happen(city: City) -> None:
    def complaint(template_id: str, text: str) -> str:
        return differences(replace(city.questions[template_id], question=text), city.book)[0]

    calm = next(
        deal
        for deal in city.book.live("2024년", "노원구")
        if "(" not in deal.name
        and not [other for other in city.book.every("2024년", "노원구") if other.seq == deal.seq and other.cancelled]
    )
    assert "해제된 거래가 더 비싸지 않습니다" in complaint(
        "K08",
        f"2024년에 노원구 {calm.dong} '{calm.name}' 단지에서 가장 비싸게 거래된 금액은 몇 만원인가요? 그 값이면 제값을 주고 "
        "산 걸까요?",
    )
    buyers = (
        "{}에 서울 아파트를 누가 샀는지 궁금합니다. 매수자가 개인, 법인, 공공기관, 기타인 거래가 각각 몇 건인지 이 순서대로 "
        "한 행씩 적어 주세요."
    )
    assert "빈 값이나 다른 구분" in complaint("K10", buyers.format("2023년"))
    years = (
        "앞으로 오를 곳을 찾는 데 참고하려고 합니다. {}과 {}의 평균 거래금액을 견줘 가장 큰 비율로 오른 구는 어디이고, 몇 % "
        "올랐나요? 소수 첫째 자리까지 반올림해 주세요."
    )
    assert "바로 앞 해와" in complaint("K14", years.format("2023년", "2024년"))


def test_a_question_the_data_could_answer_is_noticed(city: City) -> None:
    def complaint(template_id: str, text: str, book: Book = city.book) -> str:
        return "".join(differences(replace(city.questions[template_id], question=text), book))

    first, second = Counter(deal.dong for deal in city.book.live("2025년", "노원구")).most_common(2)
    which = "{} {}, {} 가운데 어느 쪽에 집을 마련하는 것이 더 나은 선택일까요?"
    assert complaint("K03", which.format("노원구", first[0], second[0])) == ""
    assert "거래가 없는 구나 동" in complaint("K03", which.format("노원구", first[0], "없는동"))
    assert "같은 동을 두 번" in complaint("K03", which.format("노원구", first[0], first[0]))
    gangnam = next(deal.dong for deal in city.book.live("2025년", "강남구") if deal.dong != "대치동")
    assert "예로 적힌 동" in complaint("K03", which.format("강남구", gangnam, "대치동"))

    home = next(deal for deal in city.book.live("2025년", "노원구") if "(" not in deal.name and int(deal.area) == 84)
    when = f"노원구 {home.dong} '{home.name}' 단지 전용 84㎡가 {{}}억원을 넘는 것은 언제쯤일까요?"
    assert "이미 넘은 금액" in complaint("K02", when.format(1))
    assert "너무 먼 금액" in complaint("K02", when.format(900))

    # 그 기간에 값이 하나라도 있는 자료라면 셀 수 있는 질문이다.
    text = "2022년에 노원구에서 계약된 아파트 가운데 아직 등기를 마치지 않은 것은 몇 건인가요?"
    assert complaint("K06", text) == ""
    registered = [
        deal._replace(registered=deal.day) if n == 0 else deal
        for n, deal in enumerate(city.book.every("2022년", "노원구"))
    ]
    book = Book([*city.book.live("2025년", "노원구"), *registered])
    assert "그 기간의 자료에 값이 있습니다" in complaint("K06", text, book)


def test_the_highest_price_asked_was_beaten_by_a_cancelled_deal(city: City) -> None:
    pattern, reader = READERS["K08"]
    texts = {draft.question for draft in filled(city, "K08", 300)}
    assert len(texts) >= 30
    for text in texts:
        reader(city.book, **pattern.fullmatch(text).groupdict())


def test_growth_is_never_from_the_year_before(city: City) -> None:
    pattern, _ = READERS["K14"]
    pairs = {pattern.fullmatch(draft.question).group("before", "after") for draft in filled(city, "K14", 300)}
    assert len(pairs) == 30  # 두 해 넘게 떨어진 해의 짝 열에 한 해 전체, 상반기, 하반기
    for before, after in pairs:
        assert int(after[:4]) - int(before[:4]) >= 2, (before, after)
        assert before[5:] == after[5:], (before, after)


def test_growth_that_moves_when_the_means_are_rounded_first_is_refused(city: City) -> None:
    need = dict(next(filled(city, "K14", 1)).needs)["반올림한 평균으로 계산해도 같은 상승률"]

    def fits(before: str, after: str) -> int:
        means = f"SELECT '가상구' AS sgg_nm, {before}::numeric AS before, {after}::numeric AS after"
        query = re.sub(r"(?s)(?<=WITH per_gu AS \(\n).*?(?=\n\)\n)", means, need)
        assert query != need
        return city.pool.number(query)

    assert fits("1000.4", "1101.4") == 1
    assert fits("1000.4", "1001.6") == 0  # 0.1%인데 1000과 1002로 계산하면 0.2%다


# 틀의 성질

# 틀마다 (해제 제외 말고 더 쓰는 규칙, 함정의 수, 열, 행의 수)
SHAPES = {
    "K07": ({FACT_AND_JUDGEMENT}, 1, (real(0),), 1),
    "K08": ({FIND_APT, FACT_AND_JUDGEMENT}, 1, (INT,), 1),
    "K09": ({FACT_AND_JUDGEMENT}, 1, (TEXT, INT), 1),
    "K10": (set(), 2, (TEXT, INT), 4),
    "K11": (set(), 2, (real(1),), 1),
    "K12": ({PARTLY_OUT}, 1, (INT,), 1),
    "K13": (set(), 1, (INT,), 1),
    "K14": (set(), 1, (TEXT, real(1)), 1),
}


def test_status_rules_traps_and_columns_of_the_templates(city: City) -> None:
    for template_id, (rules, traps, columns, rows) in SHAPES.items():
        question = city.questions[template_id]
        assert question.id == template_id
        assert question.category == "답하지 않는 질문의 경계"
        assert question.status is Status.ANSWERED
        assert question.rules[0] == LIVE_ONLY
        assert set(question.rules[1:]) == rules, template_id
        assert set(question.rules) <= set(RULE_MEANINGS)
        assert len({trap.mistake for trap in question.traps}) == len(question.traps) == traps, template_id
        assert tuple((column.kind, column.digits) for column in question.columns) == columns, template_id
        assert len(question.rows) == rows, template_id
        assert question.row_order is RowOrder.GIVEN
    assert set(SHAPES) == set(READERS)


def test_mixed_questions_do_not_say_which_part_to_answer(city: City) -> None:
    for template_id in ("K07", "K08", "K09", "K12"):
        text = city.questions[template_id].question
        assert text.count("까요") + text.count("전세") == 1, template_id
        assert not re.search(r"빼고|제외|답할 수 있는|자료에 있는|가능한|만 알려|만 답", text), template_id


def test_digits_are_said_by_the_question(city: City) -> None:
    for template_id in SHAPES:
        question = city.questions[template_id]
        digits = [column.digits for column in question.columns if column.digits is not None]
        said = {"정수로 반올림": 0, "소수 첫째 자리까지 반올림": 1}
        assert digits == [value for words, value in said.items() if words in question.question], template_id


def test_sql_has_nothing_that_changes_between_databases(city: City) -> None:
    for template_id in SHAPES:
        question = city.questions[template_id]
        for sql in (question.sql, *(trap.sql for trap in question.traps)):
            assert sql is not None
            assert "trade_id" not in sql, template_id
            assert "interval" not in sql.lower(), template_id
        if len(question.rows) > 1:
            assert "ORDER BY" in question.sql, template_id


def test_answers_carry_no_judgement(city: City) -> None:
    # 세금, 추천, 전망에 닿는 질문의 정답은 거래에서 센 수와 구·동·매수자 구분의 이름뿐이다.
    names = {region.sgg_nm for region in SEOUL_GU} | {deal.dong for deal in city.book.every()}
    kinds = {"개인", "법인", "공공기관", "기타"}
    for template_id in SHAPES:
        for row in city.questions[template_id].rows:
            assert all(value in names | kinds for value in row if isinstance(value, str)), template_id
