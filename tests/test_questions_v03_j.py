"""종류 J(날짜와 기간)의 틀을 본다.

보는 법은 종류 G의 것(test_questions_v03_g.py)과 같다. 질문 글을 정규식으로 읽어 거래 목록에서 SQL 없이 다시 센 값과
정답을 견준다. 실제 분포를 닮은 가짜 도시(make_city)에서는 문항을, 경계에 걸린 거래로만 만든 도시(make_edges)에서는
함정을 걸기 전의 초안을 본다.

경계 도시의 등기일자와 해제사유발생일은 J의 틀이 묻는 경계(30, 60, 90일, 달의 끝, 해의 끝) 가까이로 다시 뽑는다.
"""

from __future__ import annotations

import random
import re
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import Decimal, localcontext
from itertools import product

import pytest
from conftest import temporary_agent, temporary_schema
from fake_city import load_city, make_city, make_edges
from recount import (
    DONG,
    GU,
    TENTH,
    WHEN,
    WHOLE,
    YEAR,
    Book,
    Deal,
    Row,
    amounts,
    days_of,
    deals_of,
    is_direct,
    mean,
    middle,
    percent,
    rows_differ,
)

from real_estate_qa_agent.answer import Status
from real_estate_qa_agent.parse import Trade
from real_estate_qa_agent.questions.build import draw_question, settle
from real_estate_qa_agent.questions.check import set_problems
from real_estate_qa_agent.questions.draft import LIVE_ONLY, PARTLY_OUT, RULE_MEANINGS, WHOLE_AREA, Draft
from real_estate_qa_agent.questions.draw import DATA_LAST, Draw, Pool, Rejected
from real_estate_qa_agent.questions.spec import Kind, Question, RowOrder
from real_estate_qa_agent.questions.templates import templates_of
from real_estate_qa_agent.questions.templates.j_dates import RELATIVE, SEASONS
from real_estate_qa_agent.sqltool import SqlTool

# 세트를 굳힐 때 쓰는 seed(questions.SEEDS)는 여기서 쓰지 않는다.
SEED = "가짜 도시"
J = {template_id: template for template_id, template in templates_of("v0.3").items() if template_id[0] == "J"}


# 가짜 도시

TO_REGISTER = (0, 13, 14, 15, 16, 28, 29, 30, 31, 59, 60, 61, 89, 90, 91, 200, 366)
TO_CANCEL = (0, 13, 14, 15, 16, 29, 30, 31)
LATE_CANCEL = range(40, 500, 20)  # 성기게 두어 가장 오래 걸린 거래가 둘인 구도 나온다


def redated(trades: Sequence[Trade], seed: int = 13) -> list[Trade]:
    """등기일자와 해제사유발생일을 다시 뽑은 목록. 계약일이 달의 첫 이틀, 15일, 끝 이틀이라 달과 해의 끝에도 걸린다."""
    rng = random.Random(seed)
    changed = []
    for trade in trades:
        if trade.rgst_date is not None:
            registered = trade.deal_date + timedelta(days=rng.choice(TO_REGISTER))
            changed.append(replace(trade, rgst_date=registered))
        elif trade.cdeal_day is not None:
            days = rng.choice(TO_CANCEL if rng.random() < 0.6 else LATE_CANCEL)
            changed.append(replace(trade, cdeal_day=trade.deal_date + timedelta(days=days)))
        else:
            changed.append(trade)
    return changed


def thicker(trades: Sequence[Trade]) -> list[Trade]:
    """작년 하반기와 그 앞뒤 한 달의 거래를 두 번씩 더 넣은 목록. J02가 고르는 동(반년에 30건 이상)이 그대로는 드물다."""
    around = [trade for trade in trades if date(2025, 6, 1) <= trade.deal_date < date(2026, 2, 1)]
    return [*trades, *around, *around]


@dataclass(frozen=True)
class City:
    trades: list[Trade]
    deals: list[Deal]
    book: Book
    pool: Pool
    tool: SqlTool


@contextmanager
def loaded(trades: list[Trade]) -> Iterator[City]:
    with temporary_schema() as owner, temporary_agent(owner) as agent_db:
        load_city(owner, trades)
        deals = deals_of(trades)
        yield City(trades, deals, Book(deals), Pool(agent_db.agent), SqlTool(agent_db.agent))


@pytest.fixture(scope="module")
def city() -> Iterator[City]:
    with loaded(make_city()) as made:
        yield made


@pytest.fixture(scope="module")
def questions(city: City) -> dict[str, Question]:
    return {template_id: draw_question(J[template_id], SEED, city.pool, city.tool).question for template_id in J}


@pytest.fixture(scope="module")
def others(city: City) -> list[Question]:
    """다른 seed 여섯으로 뽑은 문항들."""
    return [
        draw_question(template, f"다른 seed {n}", city.pool, city.tool).question
        for n, template in product(range(6), J.values())
    ]


@pytest.fixture(scope="module")
def edges() -> Iterator[City]:
    with loaded(thicker(redated(make_edges()))) as made:
        yield made


# 질문 글을 읽어 다시 센다. 물을 수 없는 값이면 AssertionError로 알린다

Reader = Callable[..., list[Row]]
READERS: dict[str, tuple[re.Pattern[str], Reader]] = {}


def reads(template_id: str, *parts: str) -> Callable[[Reader], Reader]:
    def register(reader: Reader) -> Reader:
        READERS[template_id] = (re.compile("".join(parts)), reader)
        return reader

    return register


def said_in(question: Question | Draft, template_id: str) -> dict[str, str]:
    found = READERS[template_id][0].fullmatch(question.question)
    assert found, f"질문 글을 읽지 못했습니다: {question.question}"
    return found.groupdict()


def recount(question: Question, book: Book) -> list[Row]:
    with localcontext(prec=50):
        return READERS[question.id][1](book, **said_in(question, question.id))


def differences(question: Question, book: Book) -> list[str]:
    try:
        return rows_differ(question, recount(question, book))
    except AssertionError as exc:
        return [f"{question.id}: {exc}"]


def between(book: Book, first: str, last: str, gu: str) -> list[Deal]:
    """first의 첫날부터 last의 마지막 날까지 계약된 거래(해제 제외). '2025년 7월'처럼 적는다."""
    start, end = days_of(first)[0], days_of(last)[1]
    return [deal for deal in book.live(gu=gu) if start <= deal.day <= end]


# 상대적인 말. 2026년 10월에서 본 것이다. 올해는 2026년 1월부터 10월까지, 작년은 2025년, 지난 분기는 2026년 3분기다


@reads(
    "J01",
    GU,
    r"의 아파트 매매 건수는 지난 분기에 그 앞 분기보다 몇 건 늘거나 줄었나요\? 줄었으면 음수로 적어 주세요\.",
)
def _(book: Book, gu: str) -> list[Row]:
    return [(len(book.live("2026년 3분기", gu)) - len(book.live("2026년 2분기", gu)),)]


@reads("J02", "작년 하반기에 ", GU, " ", DONG, r"에서 거래된 아파트의 평균 거래금액은 몇 만원인가요\? ", WHOLE)
def _(book: Book, gu: str, dong: str) -> list[Row]:
    return [(mean(amounts(book.live("2025년 하반기", gu, dong))),)]


def recent_84(book: Book, gu: str, first: int, last: int = 10) -> list[Row]:
    deals = between(book, f"2026년 {first}월", f"2026년 {last}월", gu)
    return [(middle(deal.amount for deal in deals if 84 <= deal.area < 85),)]


@reads(
    "J03",
    r"최근 (?P<n>\d)개월 동안 ",
    GU,
    r"에서 거래된 전용 84㎡ 아파트의 거래금액 중앙값은 몇 만원인가요\? ",
    TENTH,
)
def _(book: Book, n: str, gu: str) -> list[Row]:
    return recent_84(book, gu, {"3": 8, "6": 5, "9": 2}[n])


def until_october(book: Book, year: int, gu: str) -> int:
    return len(between(book, f"{year}년 1월", f"{year}년 10월", gu))


@reads(
    "J04",
    "올해 ",
    GU,
    r"의 아파트 매매 건수는 작년 같은 기간보다 몇 % 늘거나 줄었나요\? 줄었으면 음수로, ",
    TENTH,
)
def _(book: Book, gu: str) -> list[Row]:
    before, after = until_october(book, 2025, gu), until_october(book, 2026, gu)
    return [(percent(after - before, before),)]


# 요일, 계절, 해를 넘는 기간


def on_days(deals: list[Deal], *weekdays: int) -> int:
    """계약일이 그 요일인 거래의 수. 월요일이 1이고 일요일이 7이다."""
    return sum(deal.day.isoweekday() in weekdays for deal in deals)


@reads(
    "J05",
    WHEN,
    "에 ",
    GU,
    r"에서 계약된 아파트 매매 가운데 계약일이 토요일이나 일요일인 거래는 몇 %인가요\? ",
    TENTH,
)
def _(book: Book, when: str, gu: str) -> list[Row]:
    deals = book.live(when, gu)
    return [(percent(on_days(deals, 6, 7), len(deals)),)]


@reads(
    "J06",
    WHEN,
    " ",
    GU,
    r"의 아파트 매매 건수를 계약일의 요일마다 한 행씩, 월요일부터 일요일까지 차례로 알려 주세요\. ",
    r"요일과 건수를 적어 주세요\.",
)
def _(book: Book, when: str, gu: str) -> list[Row]:
    rows = [(weekday, on_days(book.live(when, gu), weekday)) for weekday in range(1, 8)]
    assert all(n for _, n in rows), "거래가 없는 요일이 있습니다"
    return rows


SEASON_MONTHS = {"봄": (3, 5), "여름": (6, 8), "가을": (9, 11)}


def count_and_mean(deals: list[Deal]) -> list[Row]:
    return [(len(deals), mean(amounts(deals)))]


@reads(
    "J07",
    YEAR,
    r" (?P<season>봄|여름|가을)에 ",
    GU,
    r"에서 거래된 아파트는 몇 건이고, 평균 거래금액은 몇 만원인가요\? 평균은 정수로 반올림하고, 두 값을 한 행에 적어 주세요\.",
)
def _(book: Book, year: str, season: str, gu: str) -> list[Row]:
    first, last = SEASON_MONTHS[season]
    assert (int(year), last) <= DATA_LAST, "자료가 끝난 뒤의 달이 든 계절입니다"
    return count_and_mean(between(book, f"{year}년 {first}월", f"{year}년 {last}월", gu))


def month_rows(book: Book, gu: str, months: list[tuple[int, int]]) -> list[Row]:
    rows = [(f"{year}{month:02d}", len(book.live(f"{year}년 {month}월", gu))) for year, month in months]
    assert all(n for _, n in rows), "거래가 없는 달이 있습니다"
    return rows


@reads(
    "J08",
    YEAR,
    r" (?P<first>\d{2})월부터 이듬해 (?P<last>\d)월까지 ",
    GU,
    r"의 아파트 매매 건수를 달마다 한 행씩, 이른 달부터 차례로 알려 주세요\. 달과 건수를 적어 주세요\.",
)
def _(book: Book, year: str, first: str, last: str, gu: str) -> list[Row]:
    this_year = [(int(year), month) for month in range(int(first), 13)]
    return month_rows(book, gu, this_year + [(int(year) + 1, month) for month in range(1, int(last) + 1)])


# 두 날짜 사이


def by_days(days: list[int], *limits: int) -> list[Row]:
    """걸린 날을 네 구간으로 나눈 건수. limits는 앞의 세 구간에 드는 마지막 날이다."""
    lows = (-1, *limits)
    sizes = [
        sum(low < n <= high for n in days) for low, high in zip(lows, (*limits, max(days, default=0)), strict=True)
    ]
    assert all(sizes), "거래가 없는 구간이 있습니다"
    return list(zip(("30일 이하", "31일 이상 60일 이하", "61일 이상 90일 이하", "91일 이상"), sizes, strict=True))


def days_to_register(deals: list[Deal]) -> list[int]:
    return [(deal.registered - deal.day).days for deal in deals if deal.registered]


@reads(
    "J09",
    WHEN,
    "에 ",
    GU,
    r"에서 계약되고 등기까지 마친 아파트 매매를 계약일부터 등기일까지 걸린 날로 나누면 30일 이하, 31일 이상 60일 이하, ",
    r"61일 이상 90일 이하, 91일 이상이 각각 몇 건인가요\? 이 순서대로 한 행씩, 구간과 건수를 적어 주세요\.",
)
def _(book: Book, when: str, gu: str) -> list[Row]:
    return by_days(days_to_register(book.live(when, gu)), 30, 60, 90)


@reads(
    "J10",
    WHEN,
    "에 ",
    GU,
    r"에서 계약된 아파트 매매 가운데 계약한 달이 끝나기 전에 등기까지 마친 거래는 몇 건인가요\?",
)
def _(book: Book, when: str, gu: str) -> list[Row]:
    registered = [deal for deal in book.live(when, gu) if deal.registered]
    return [(sum(deal.registered.replace(day=1) == deal.day.replace(day=1) for deal in registered),)]


def cancelled_in(book: Book, when: str | None, gu: str) -> list[Deal]:
    """그때 계약됐다가 해제된 거래."""
    return [deal for deal in book.every(when, gu) if deal.cancelled]


@reads(
    "J11",
    WHEN,
    "에 ",
    GU,
    r"에서 계약된 아파트 매매 가운데 해제사유발생일이 이듬해 이후인 거래는 몇 건인가요\?",
)
def _(book: Book, when: str, gu: str) -> list[Row]:
    return [(sum(deal.cancelled.year > deal.day.year for deal in cancelled_in(book, when, gu)),)]


@reads(
    "J12",
    WHEN,
    "에 ",
    GU,
    r"에서 계약됐다가 해제된 아파트 매매 가운데 계약일부터 해제사유발생일까지 가장 오래 걸린 거래는 계약일이 언제이고 며칠 ",
    r"걸렸나요\? 계약일은 2020-01-01처럼 적고, 계약일과 날수를 한 행에 적어 주세요\.",
)
def _(book: Book, when: str, gu: str) -> list[Row]:
    spans = sorted(((deal.cancelled - deal.day).days, deal.day) for deal in cancelled_in(book, when, gu))
    (second, _), (longest, day) = spans[-2:]
    assert second != longest, "동률이 있습니다"
    return [(str(day), longest)]


# 기간의 일부에만 값이 있는 항목. 값이 있는 거래만으로 센다


def share_of_known(values: list[str | None], wanted: str) -> list[Row]:
    known = [value for value in values if value is not None]
    assert len(known) < len(values), "모든 거래에 값이 있습니다"
    return [(percent(known.count(wanted), len(known)),)]


@reads("J13", WHEN, "에 ", GU, r"에서 거래된 아파트 가운데 직거래는 몇 %인가요\? ", TENTH)
def _(book: Book, when: str, gu: str) -> list[Row]:
    return share_of_known([deal.how for deal in book.live(when, gu)], "직거래")


def parties(book: Book, first: str, last: str, gu: str, who: str) -> list[str | None]:
    deals = between(book, first, last, gu)
    return [deal.seller if who == "매도자" else deal.buyer for deal in deals]


@reads(
    "J14",
    r"(?P<first>\d{4}년 \d{1,2}월)부터 (?P<last>\d{4}년 \d{1,2}월)까지 ",
    GU,
    r"에서 거래된 아파트 가운데 (?P<who>매도자|매수자)가 법인인 거래는 몇 %인가요\? ",
    TENTH,
)
def _(book: Book, first: str, last: str, gu: str, who: str) -> list[Row]:
    return share_of_known(parties(book, first, last, gu, who), "법인")


def test_every_template_of_this_kind_has_a_reader() -> None:
    assert len(J) == 14
    assert sorted(READERS) == sorted(J)


# 실제 분포를 닮은 도시: 문항


def test_answers_match_a_recount_without_sql(
    city: City, questions: dict[str, Question], others: list[Question]
) -> None:
    assert [line for question in (*questions.values(), *others) for line in differences(question, city.book)] == []


def test_recount_notices_a_wrong_answer(city: City, questions: dict[str, Question]) -> None:
    # 위의 시험이 언제나 통과하는 것이 아닌지 본다. 정답의 마지막 행에서 값을 하나씩 바꾼다.
    for question in questions.values():
        *head, last = question.rows
        for index, value in enumerate(last):
            changed = f"{value}x" if isinstance(value, str) else value + 1
            wrong = replace(question, rows=(*head, (*last[:index], changed, *last[index + 1 :])))
            assert len(differences(wrong, city.book)) == 1, question.id


def test_answers_do_not_depend_on_the_order_of_loading(city: City, questions: dict[str, Question]) -> None:
    with loaded(city.trades[::-1]) as other:
        assert set_problems(other.tool, list(questions.values())) == []


def mistaken(book: Book, template_id: str, mistake: str, said: dict[str, str]) -> list[Row]:
    """함정이 말하는 실수를 Python으로 저질러 낸 답. 해제와 면적의 실수는 거래 쪽을 바꿔서 따로 본다."""
    when, gu = said.get("when"), said["gu"]
    here = book.live(when, gu) if when else []
    match template_id, mistake:
        case "J01", "아직 끝나지 않은 이번 분기를 지난 분기로 읽음":
            return [(len(book.live("2026년 10월", gu)) - len(book.live("2026년 3분기", gu)),)]
        case "J01", "빼는 차례를 바꿈":
            return [(len(book.live("2026년 2분기", gu)) - len(book.live("2026년 3분기", gu)),)]
        case "J02", "올해 하반기로 읽음" | "재작년 하반기로 읽음":
            year = 2026 if "올해" in mistake else 2024
            deals = book.live(f"{year}년 하반기", gu, said["dong"])
            return [(mean(amounts(deals)) if deals else None,)]
        case "J03", "한 달 앞에서 시작해 한 달을 더 넣음":
            return recent_84(book, gu, 10 - int(said["n"]))
        case "J03", "기준 달을 빼고 그 앞의 달까지 셈":
            return recent_84(book, gu, 10 - int(said["n"]), 9)
        case "J04", "작년 전체와 견줌":
            before = len(book.live("2025년", gu))
            return [(percent(until_october(book, 2026, gu) - before, before),)]
        case "J04", "작년과 재작년을 견줌":
            before, after = until_october(book, 2024, gu), until_october(book, 2025, gu)
            return [(percent(after - before, before),)]
        case "J05", "일요일이 0인 번호에서 6과 7을 고름":
            return [(percent(on_days(here, 6), len(here)),)]
        case "J05", "일요일이 0인 번호에서 5와 6을 고름":
            return [(percent(on_days(here, 5, 6), len(here)),)]
        case "J06", "일요일부터 적음":
            return [(weekday % 7, on_days(here, weekday)) for weekday in (7, 1, 2, 3, 4, 5, 6)]
        case "J07", "계절 대신 달력의 분기로 읽음":
            quarter = {"봄": 2, "여름": 3, "가을": 4}[said["season"]]
            return count_and_mean(book.live(f"{said['year']}년 {quarter}분기", gu))
        case "J08", _:
            year, first, last = (int(said[name]) for name in ("year", "first", "last"))
            if mistake == "해를 보지 않고 월의 숫자로 줄 세움":
                return sorted(READERS["J08"][1](book, **said), key=lambda row: row[0][4:])
            assert mistake == f"이듬해가 아니라 {year}년의 1월 ~ {last}월로 읽음"
            return month_rows(book, gu, [(year, month) for month in (*range(first, 13), *range(1, last + 1))])
        case "J09", "등기일자가 없는 거래를 마지막 구간에 넣음":
            *head, (label, n) = READERS["J09"][1](book, **said)
            return [*head, (label, n + sum(deal.registered is None for deal in here))]
        case "J09", "딱 30일, 60일, 90일인 거래를 다음 구간에 넣음":
            return by_days(days_to_register(here), 29, 59, 89)
        case "J10", "달이 끝나기 전이 아니라 30일 안에 등기된 것을 셈":
            return [(sum(days <= 30 for days in days_to_register(here)),)]
        case "J10", "계약한 달이 아니라 계약한 해 안에 등기된 것을 셈":
            return [(sum(deal.registered.year == deal.day.year for deal in here if deal.registered),)]
        case "J11", "해를 넘긴 것만 고르지 않고 해제된 거래를 모두 셈":
            return [(len(cancelled_in(book, when, gu)),)]
        case "J11", "계약한 해를 보지 않고 그 뒤에 해제된 거래를 모두 셈":
            last_day = days_of(when)[1]
            return [(sum(deal.cancelled > last_day for deal in cancelled_in(book, None, gu)),)]
        case "J12", "가장 늦게 해제된 거래를 고름":
            deal = min(cancelled_in(book, when, gu), key=lambda deal: (-deal.cancelled.toordinal(), deal.day))
            return [(str(deal.day), (deal.cancelled - deal.day).days)]
        case "J12", "계약일이 아니라 해제사유발생일을 적음":
            deal = max(cancelled_in(book, when, gu), key=lambda deal: deal.cancelled - deal.day)
            return [(str(deal.cancelled), (deal.cancelled - deal.day).days)]
        case "J13", "거래유형이 없는 달의 거래도 분모에 넣음":
            return [(percent(sum(map(is_direct, here)), len(here)),)]
        case "J14", _:
            assert mistake == f"{said['who']} 구분이 없는 달의 거래도 분모에 넣음"
            found = parties(book, said["first"], said["last"], gu, said["who"])
            return [(percent(found.count("법인"), len(found)),)]
    raise AssertionError(f"{template_id}의 함정을 흉내 낼 줄 모릅니다: {mistake}")


def test_traps_make_the_mistake_they_name(city: City, questions: dict[str, Question], others: list[Question]) -> None:
    def changed(**change: Callable[[Deal], object]) -> Book:
        return Book(deal._replace(**{name: value(deal) for name, value in change.items()}) for deal in city.deals)

    # 해제된 거래도 이루어진 거래로 보는 장부와, 면적을 잘못 고르는 장부 둘(고르지 않을 거래의 면적을 1로 둔다)
    books = {
        "해제된 거래를 넣음": changed(cancelled=lambda deal: None),
        "전용면적이 꼭 84인 것만 고름": changed(area=lambda deal: Decimal(84 if deal.area == 84 else 1)),
        "전용면적을 반올림해서 고름": changed(
            area=lambda deal: Decimal(84 if Decimal("83.5") <= deal.area < Decimal("84.5") else 1)
        ),
    }
    seen = 0
    for question in (*questions.values(), *others):
        said = said_in(question, question.id)
        for trap in question.traps:
            seen += 1
            if trap.mistake in books:
                expected = recount(question, books[trap.mistake])
            else:
                expected = mistaken(city.book, question.id, trap.mistake, said)
            answer = replace(question, rows=city.tool.run(trap.sql).rows)
            assert rows_differ(answer, expected) == [], f"{question.id} {trap.mistake}"
    assert seen == 7 * sum(TRAPS.values())


# 경계에 걸린 거래로만 만든 도시: 초안

DRAFTS = 12  # 틀마다 견주는 초안의 수(서로 다른 질문)


def drafts_of(city: City, template_id: str, seed: str = "경계") -> Iterator[Draft]:
    for attempt in range(1_000):
        try:
            yield J[template_id].fill(Draw(city.pool, seed, template_id, attempt))
        except Rejected:
            continue


def agrees(city: City, template_id: str, draft: Draft) -> bool:
    """버리는 규칙(함정과 최소 건수는 뺀 것)과 다시 세는 함수가 같은 말을 하는지 본다. 둘 다 버리면 False다."""
    said = said_in(draft, template_id)
    assert (draft.base is None) == (template_id not in BASES), template_id
    if draft.base is not None:
        assert city.pool.number(draft.base) == BASES[template_id](city.book, said), draft.question
    try:
        kept = settle(J[template_id], replace(draft, traps=[], min_base=0), city.pool, city.tool)
    except Rejected as exc:
        kept, reason = None, str(exc)
    try:
        with localcontext(prec=50):
            rows = READERS[template_id][1](city.book, **said)
    except AssertionError as exc:
        assert kept is None, f"버리지 않은 값입니다({exc}): {draft.question}"
        return False
    if kept is None:
        assert reason == "정답에 0이 있음" and any(0 in row for row in rows), f"{reason}: {draft.question}"
        return False
    assert rows_differ(kept, rows) == []
    return True


def deals_of_season(book: Book, said: dict[str, str]) -> int:
    first, last = SEASON_MONTHS[said["season"]]
    return len(between(book, f"{said['year']}년 {first}월", f"{said['year']}년 {last}월", said["gu"]))


def recent_deals(book: Book, said: dict[str, str]) -> int:
    deals = between(book, f"2026년 {11 - int(said['n'])}월", "2026년 10월", said["gu"])
    return sum(84 <= deal.area < 85 for deal in deals)


# 평균, 중앙값, 비율이 거래 몇 건에서 나왔는지. 비율이면 분모다.
BASES: dict[str, Callable[[Book, dict[str, str]], int]] = {
    "J02": lambda book, said: len(book.live("2025년 하반기", said["gu"], said["dong"])),
    "J03": recent_deals,
    "J04": lambda book, said: until_october(book, 2025, said["gu"]),
    "J05": lambda book, said: len(book.live(said["when"], said["gu"])),
    "J07": deals_of_season,
    "J13": lambda book, said: sum(deal.how is not None for deal in book.live(said["when"], said["gu"])),
    "J14": lambda book, said: sum(value is not None for value in parties(book, **said)),
}


@pytest.mark.parametrize("template_id", sorted(J))
def test_sql_means_what_the_question_says(edges: City, template_id: str) -> None:
    verdicts: dict[str, bool] = {}
    for draft in drafts_of(edges, template_id):
        if draft.question not in verdicts:
            verdicts[draft.question] = agrees(edges, template_id, draft)
        if sum(verdicts.values()) == DRAFTS:
            return
    raise AssertionError(f"견줄 수 있는 초안이 {sum(verdicts.values())}개뿐입니다")


# 틀의 성질

TRAPS = dict(zip(sorted(J), (3, 2, 4, 3, 3, 2, 2, 3, 2, 2, 2, 2, 2, 1), strict=True))
RULES = {
    **dict.fromkeys(("J01", "J02", "J04"), (LIVE_ONLY, RELATIVE)),
    "J03": (LIVE_ONLY, WHOLE_AREA, RELATIVE),
    **dict.fromkeys(("J05", "J06", "J08", "J09", "J10"), (LIVE_ONLY,)),
    "J07": (LIVE_ONLY, SEASONS),
    **dict.fromkeys(("J11", "J12"), ()),  # 해제된 거래를 묻는다
    **dict.fromkeys(("J13", "J14"), (LIVE_ONLY, PARTLY_OUT)),
}
INT, TEXT, LABEL, WHOLE_NUMBER, TENTHS = (
    (Kind.INT, None),
    (Kind.TEXT, None),
    (Kind.LABEL, None),
    (Kind.REAL, 0),
    (Kind.REAL, 1),
)
COLUMNS = {
    "J02": (WHOLE_NUMBER,),
    "J07": (INT, WHOLE_NUMBER),
    "J12": (TEXT, INT),
    **dict.fromkeys(("J01", "J10", "J11"), (INT,)),
    **dict.fromkeys(("J03", "J04", "J05", "J13", "J14"), (TENTHS,)),
    **dict.fromkeys(("J06", "J08", "J09"), (LABEL, INT)),
}


def test_status_rules_traps_and_columns_of_the_templates(questions: dict[str, Question]) -> None:
    for template_id, question in questions.items():
        assert question.id == template_id
        assert question.category == "날짜와 기간"
        assert question.status is Status.ANSWERED
        assert question.row_order is RowOrder.GIVEN
        assert question.rules == RULES[template_id], template_id
        assert len(question.traps) == TRAPS[template_id], template_id
        assert len({trap.mistake for trap in question.traps}) == len(question.traps)
        assert tuple((column.kind, column.digits) for column in question.columns) == COLUMNS[template_id]


def test_rules_of_this_kind_are_registered_with_these_words() -> None:
    assert (RELATIVE, SEASONS) == ("기준 달", "계절")
    assert RULE_MEANINGS[RELATIVE] == (
        "오늘 날짜가 주어지지 않으므로 '올해', '작년', '최근' 같은 말은 2026년 10월을 기준으로 읽는다(시스템 프롬프트)."
    )
    assert RULE_MEANINGS[SEASONS] == "봄은 3 ~ 5월, 여름은 6 ~ 8월, 가을은 9 ~ 11월로 읽는다(관용적인 읽는 법)."
    assert DATA_LAST == (2026, 10)


def test_questions_do_not_say_what_the_rule_decides(city: City) -> None:
    # 읽는 법을 질문이 말해 주면 그 읽는 법을 재는 문항이 아니다.
    said = {RELATIVE: r"\d{4}년|\d월|기준", SEASONS: r"\d월", PARTLY_OUT: r"값이|있는 거래|빼|제외|만으로"}
    for template_id, rules in RULES.items():
        for rule in set(rules) & set(said):
            for draft in drafts_of(city, template_id):
                assert not re.search(said[rule], draft.question), draft.question


def test_question_text_says_how_it_is_graded(questions: dict[str, Question]) -> None:
    for template_id, question in questions.items():
        text = question.question
        digits = {column.digits for column in question.columns if column.kind is Kind.REAL}
        assert (0 in digits) == ("정수로 반올림" in text), template_id
        assert (1 in digits) == ("소수 첫째 자리까지 반올림" in text), template_id
        assert (len(question.rows) > 1) == ("한 행씩" in text), template_id
        assert ("음수로" in text) == (template_id in ("J01", "J04")), template_id


def test_sql_has_nothing_that_changes_between_databases(questions: dict[str, Question]) -> None:
    for template_id, question in questions.items():
        for sql in (question.sql, *(trap.sql for trap in question.traps)):
            assert sql is not None
            assert "trade_id" not in sql, template_id
            # 날수는 날짜끼리 뺀 정수로 낸다. interval 값은 도구가 돌려주는 모양이 따로 있다.
            assert "interval" not in sql.lower() and "age(" not in sql.lower(), template_id
            if len(question.rows) > 1:
                assert "ORDER BY" in sql.rsplit("\nFROM ", 1)[1], template_id


ALL_YEARS = {f"{year}년" for year in range(2020, 2026)}
# 묻는 때. 등기일자는 2023년 계약분부터 있고, 2026년 가을에는 자료가 끝난 뒤의 11월이 든다.
ASKED = {
    "J05": {(year,) for year in ALL_YEARS},
    "J06": {(f"{year} {half}반기",) for year in ALL_YEARS for half in "상하"},
    "J07": {(str(year), season) for year in range(2020, 2027) for season in SEASON_MONTHS} - {("2026", "가을")},
    "J08": {(str(year), *months) for year in range(2020, 2026) for months in (("12", "2"), ("11", "2"), ("11", "3"))},
    "J09": {("2023년",), ("2024년",), ("2025년",), ("2026년 상반기",)},
    "J10": {("2023년",), ("2024년",), ("2025년",)},
    "J11": {(year,) for year in ALL_YEARS},
    "J12": {(year,) for year in ALL_YEARS},
    "J13": {("2021년",), ("2021년 하반기",), ("2021년 4분기",)},
    "J14": {("2023년 7월", "2024년 6월"), ("2023년 1월", "2024년 12월"), ("2023년 10월", "2024년 9월")},
    "J03": {("3",), ("6",), ("9",)},
}


@pytest.mark.parametrize("template_id", sorted(ASKED))
def test_templates_ask_only_where_there_are_values(city: City, template_id: str) -> None:
    names = [name for name in READERS[template_id][0].groupindex if name not in ("gu", "dong", "who")]
    asked = {tuple(said_in(draft, template_id)[name] for name in names) for draft in drafts_of(city, template_id)}
    assert asked == ASKED[template_id]


def test_both_parties_are_asked(city: City) -> None:
    assert {said_in(draft, "J14")["who"] for draft in drafts_of(city, "J14")} == {"매도자", "매수자"}
