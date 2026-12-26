"""종류 G(여러 단계 계산)의 틀을 본다.

질문 글을 정규식으로 읽어 거래 목록에서 SQL 없이 다시 센 값과 정답을 견준다. 가짜 도시는 fake_city의 둘에서 온다.

- make_city: 실제 분포를 닮았다. 버리는 규칙과 함정까지 지난 문항을 본다. 함정 SQL이 이름대로의 실수인지도 그 실수를
  Python으로 저질러 낸 답과 견준다.
- make_edges: 조건의 경계에 걸린 거래로만 만들었다. 함정을 걸기 전의 초안을 틀마다 여럿 보고, 물을 수 없는 값(동률,
  거래가 없는 달)을 버리는 규칙과 다시 세는 함수가 똑같이 거절하는지도 견준다.

이 종류의 틀이 묻는 경계(건수가 같은 구, 같은 동, 거래가 없는 달, 한 단지에서 n건)는 그 도시에 드물어서, 아래의 함수로
거래를 조금 고쳐 싣는다.
"""

from __future__ import annotations

import random
import re
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from decimal import ROUND_HALF_EVEN, ROUND_HALF_UP, Decimal, localcontext
from itertools import accumulate, groupby, pairwise, product
from typing import Any

import pytest
from conftest import temporary_agent, temporary_schema
from fake_city import load_city, make_city, make_edges
from recount import (
    GU,
    TENTH,
    WHEN,
    WHOLE,
    YEAR,
    Book,
    Deal,
    Row,
    amounts,
    counts,
    days_of,
    deals_of,
    grouped,
    is_direct,
    mean,
    middle,
    month_of,
    percent,
    rows_differ,
)

from real_estate_qa_agent.answer import Status
from real_estate_qa_agent.parse import Trade
from real_estate_qa_agent.questions.build import draw_question, settle
from real_estate_qa_agent.questions.check import set_problems
from real_estate_qa_agent.questions.draft import LIVE_ONLY, WHOLE_AREA, Draft
from real_estate_qa_agent.questions.draw import Draw, Pool, Rejected
from real_estate_qa_agent.questions.spec import Kind, Question, RowOrder
from real_estate_qa_agent.questions.templates import templates_of
from real_estate_qa_agent.regions import SEOUL_GU
from real_estate_qa_agent.sqltool import SqlTool

# 세트를 굳힐 때 쓰는 seed(questions.SEEDS)는 여기서 쓰지 않는다.
SEED = "가짜 도시"
G = {template_id: template for template_id, template in templates_of("v0.3").items() if template_id[0] == "G"}
GU_NAMES = sorted(region.sgg_nm for region in SEOUL_GU)


# 가짜 도시


def apart(trades: Sequence[Trade]) -> list[Trade]:
    """한 해의 건수(해제 제외)가 구마다 다르게 되도록 그 구의 거래를 몇 건 한 번씩 더 넣은 목록.

    그대로 두면 해마다 건수가 같은 구가 있어 G10이 뽑히지 않는다. 2022년만 그대로 둔다. 실제 자료에서도 그해에 건수가
    같은 구가 있다.
    """
    live = grouped((t for t in trades if t.cdeal_type is None), lambda t: (t.deal_date.year, t.lawd_cd))
    more = []
    for year in (2020, 2021, 2023, 2024, 2025):
        size = 0
        for code in sorted((region.lawd_cd for region in SEOUL_GU), key=lambda code: (len(live[year, code]), code)):
            size = max(size + 1, len(live[year, code]))
            more += live[year, code][: size - len(live[year, code])]
    return [*trades, *more]


def evened(trades: Sequence[Trade]) -> list[Trade]:
    """구 안의 단지를 고르게 다시 뽑은 목록. 동마다 건수가 비슷해져 동의 순위에 동률이 자주 생긴다."""
    rng = random.Random(19)
    homes = {
        code: sorted({(t.umd_nm, t.apt_seq, t.apt_nm) for t in found})
        for code, found in grouped(trades, lambda t: t.lawd_cd).items()
    }
    moved = []
    for trade in trades:
        dong, seq, name = rng.choice(homes[trade.lawd_cd])
        moved.append(replace(trade, umd_nm=dong, apt_seq=seq, apt_nm=name))
    return moved


def with_empty_months(trades: Sequence[Trade]) -> list[Trade]:
    """구 넷 가운데 하나에서 해마다 한 달(2020년은 2월, 2021년은 3월, …)을 비운 목록. 해제된 거래만 남긴다.

    그런 달이 있으면 달을 이어 붙인 창과 '전달'이 한 달씩 어긋난다.
    """
    quiet = [region.lawd_cd for region in SEOUL_GU][::4]
    return [
        t for t in trades if t.cdeal_type or t.lawd_cd not in quiet or t.deal_date.month != 2 + t.deal_date.year % 10
    ]


def crowded(trades: Sequence[Trade]) -> list[Trade]:
    """같은 거래를 구마다 단지 넷의 84㎡ 안팎으로 모은 목록. G08과 G14가 묻는 'n건 이상 거래된 단지'의 경계에 걸린다.

    단지 둘은 이름이 같다. 이름으로 묶은 SQL은 둘을 합친다. 금액은 억원 단위로 맞춰 최고가와 최저가의 차이가 같은 단지도
    나온다.
    """
    rng = random.Random(17)
    homes = (("가온동", "현대"), ("가온동", "한신"), ("나래동", "현대"), ("나래동", "은하"))
    moved = []
    for trade in trades:
        [number] = rng.choices(range(4), weights=(5, 3, 2, 1))
        dong, name = homes[number]
        area = Decimal(rng.choice(("83.99", "84.0", "84.5", "84.97", "85.0")))
        home = {"umd_nm": dong, "apt_nm": name, "apt_seq": f"{trade.lawd_cd}-{number}"}
        moved.append(replace(trade, **home, exclu_use_ar=area, deal_amount_manwon=round(trade.deal_amount_manwon, -4)))
    return moved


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
    with loaded(apart(make_city())) as made:
        yield made


@pytest.fixture(scope="module")
def questions(city: City) -> dict[str, Question]:
    return {template_id: draw_question(G[template_id], SEED, city.pool, city.tool).question for template_id in G}


@pytest.fixture(scope="module")
def others(city: City) -> list[Question]:
    """다른 seed 여섯으로 뽑은 문항들."""
    return [
        draw_question(template, f"다른 seed {n}", city.pool, city.tool).question
        for n, template in product(range(6), G.values())
    ]


@pytest.fixture(scope="module")
def edges() -> Iterator[City]:
    with loaded(apart(with_empty_months(evened(make_edges())))) as made:
        yield made


@pytest.fixture(scope="module")
def crowded_edges() -> Iterator[City]:
    with loaded(crowded(make_edges())) as made:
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


def first_of[K](values: dict[K, Any], n: int, *, digits: int = 0, lowest: bool = False) -> list[tuple[K, Any]]:
    """값이 큰 순서로 n개. n번째와 그다음까지, 질문의 자릿수로 적었을 때 이웃한 값이 달라야 한다."""
    order = sorted(values.items(), key=lambda pair: pair[1], reverse=not lowest)[: n + 1]
    unit = Decimal(1).scaleb(-digits)
    for (_, a), (_, b) in pairwise(order):
        for mode in (ROUND_HALF_UP, ROUND_HALF_EVEN):
            assert Decimal(a).quantize(unit, mode) != Decimal(b).quantize(unit, mode), f"동률이 있습니다: {a}, {b}"
    return order[:n]


def to_digits(value: Decimal, digits: int) -> Decimal:
    return value.quantize(Decimal(1).scaleb(-digits), ROUND_HALF_UP)


def dong_of(deal: Deal) -> str:
    return deal.dong


def months_until(year: int, back: int) -> list[str]:
    """그해 1월보다 back달 앞에서 시작해 그해 12월에서 끝나는 달들."""
    numbers = range(12 * year - back, 12 * year + 12)
    return [f"{number // 12}년 {number % 12 + 1}월" for number in numbers]


def sizes_of_months(book: Book, gu: str, year: int, back: int) -> list[int]:
    sizes = [len(book.live(month, gu)) for month in months_until(year, back)]
    assert all(sizes), "거래가 없는 달이 있습니다"
    return sizes


GUS = r"(?P<gus>[가-힣]+구, [가-힣]+구, [가-힣]+구)"


@reads(
    "G01",
    WHEN,
    "에 ",
    GUS,
    r" 각각에서 아파트 매매가 가장 많았던 법정동은 어디이고 몇 건이었나요\? 구 이름의 가나다순으로 구마다 한 행씩, ",
    r"구 이름과 동 이름과 건수를 적어 주세요\.",
)
def _(book: Book, when: str, gus: str) -> list[Row]:
    three = sorted(gus.split(", "))
    assert len(set(three)) == 3
    return [(gu, *first_of(counts(book.live(when, gu), dong_of), 1)[0]) for gu in three]


@reads(
    "G02",
    WHEN,
    " ",
    GU,
    r"의 아파트 매매에서 차지하는 비중이 가장 큰 법정동 3곳을 비중이 큰 순서로 알려 주세요\. ",
    r"비중은 (?P=gu) 전체 거래 건수에서 그 동의 거래 건수가 차지하는 비율입니다\. ",
    r"동 이름과 비중\(%, 소수 첫째 자리까지 반올림\)을 적어 주세요\.",
)
def _(book: Book, when: str, gu: str) -> list[Row]:
    deals = book.live(when, gu)
    return first_of({dong: percent(n, len(deals)) for dong, n in counts(deals, dong_of).items()}, 3, digits=1)


SHARES = {"절반": 50, "80%": 80}


@reads(
    "G03",
    WHEN,
    " ",
    GU,
    r"의 법정동을 아파트 매매 건수가 많은 순서로 세우고 앞에서부터 건수를 더해 가면, 몇 번째 동까지 더했을 때 처음으로 ",
    r"구 전체 건수의 (?P<share>절반|80%) 이상이 되나요\?",
)
def _(book: Book, when: str, gu: str, share: str) -> list[Row]:
    sizes = sorted(counts(book.live(when, gu), dong_of).values(), reverse=True)
    place = next(i for i, n in enumerate(accumulate(sizes), start=1) if 100 * n >= SHARES[share] * sum(sizes))
    assert place >= 2, "동 하나로 몫이 찹니다"
    return [(place,)]


@reads(
    "G04",
    WHEN,
    "에 ",
    GU,
    r"에서 거래된 아파트를 거래금액이 높은 순서로 세우고 앞에서부터 전체 건수의 (?P<share>\d+)%만 고르면, 고른 거래의 ",
    r"평균 거래금액은 몇 만원인가요\? 고르는 건수는 전체 건수의 (?P=share)%에서 소수점 아래를 버린 수로 하고, 평균은 ",
    WHOLE,
)
def _(book: Book, when: str, gu: str, share: str) -> list[Row]:
    prices = sorted(amounts(book.live(when, gu)), reverse=True)
    return [(mean(prices[: len(prices) * int(share) // 100]),)]


@reads(
    "G05",
    WHEN,
    "에 ",
    GU,
    r"에서 거래된 아파트 가운데 그해 서울 전체 아파트 거래금액의 중앙값보다 비싸게 거래된 것은 몇 %인가요\? ",
    TENTH,
)
def _(book: Book, when: str, gu: str) -> list[Row]:
    seoul, here = middle(amounts(book.live(when))), amounts(book.live(when, gu))
    return [(percent(sum(price > seoul for price in here), len(here)),)]


def moving_averages(sizes: list[int], before: int, after: int) -> list[Decimal]:
    """자리마다 앞의 before개부터 뒤의 after개까지의 평균. 목록의 끝에 걸리면 있는 것만으로 낸다."""
    return [mean(sizes[max(0, i - before) : i + after + 1]) for i in range(len(sizes))]


@reads(
    "G06",
    GU,
    "의 월별 아파트 매매 건수로 3개월 이동평균을 구하면, ",
    YEAR,
    r" 1월부터 12월까지 가운데 이동평균이 가장 (?P<word>높은|낮은) 달은 언제이고 그 값은 몇 건인가요\? 이동평균은 ",
    r"그달과 바로 앞 두 달의 건수를 평균한 값입니다\(1월이면 앞 해 11월과 12월, 그해 1월\)\. 달은 202001처럼 여섯 ",
    r"자리로 적고, 이동평균은 소수 첫째 자리까지 반올림해 한 행에 적어 주세요\.",
)
def _(book: Book, gu: str, year: str, word: str) -> list[Row]:
    sizes = sizes_of_months(book, gu, int(year), 2)
    by_month = {f"{year}{m:02d}": value for m, value in enumerate(moving_averages(sizes, 2, 0)[2:], start=1)}
    return first_of(by_month, 1, digits=1, lowest=word == "낮은")


def longest_run(sizes: list[int]) -> int:
    grew = [after > before for before, after in pairwise(sizes)]
    return max((len(list(run)) for yes, run in groupby(grew) if yes), default=0)


@reads(
    "G07",
    YEAR,
    " 1월부터 12월까지 ",
    GU,
    r"의 월별 아파트 매매 건수를 볼 때, 건수가 전달보다 늘어난 달이 끊기지 않고 가장 길게 이어진 것은 몇 달인가요\? ",
    r"1월은 (?P<before>\d{4})년 12월과 견줍니다\.",
)
def _(book: Book, year: str, gu: str, before: str) -> list[Row]:
    assert int(before) == int(year) - 1
    months = longest_run(sizes_of_months(book, gu, int(year), 1))
    assert months >= 2, "두 달 이상 이어진 것이 없습니다"
    return [(months,)]


def price_gaps(deals: Iterable[Deal], least: int) -> dict[tuple[str, str], int]:
    """least건 이상 거래된 단지마다 최고가와 최저가의 차이."""
    homes = grouped(deals, lambda deal: (deal.name, deal.seq))
    prices = {home: amounts(group) for home, group in homes.items() if len(group) >= least}
    return {home: max(found) - min(found) for home, found in prices.items()}


def is_84(deal: Deal) -> bool:
    return 84 <= deal.area < 85


@reads(
    "G08",
    WHEN,
    "에 ",
    GU,
    r"에서 전용 84㎡가 (?P<n>\d+)건 이상 거래된 아파트 단지 가운데, 전용 84㎡의 최고 거래금액과 최저 거래금액의 차이가 ",
    r"가장 큰 단지는 어디이고 그 차이는 몇 만원인가요\? 단지명과 차이를 한 행에 적어 주세요\.",
)
def _(book: Book, when: str, gu: str, n: str) -> list[Row]:
    gaps = price_gaps(filter(is_84, book.live(when, gu)), int(n))
    assert gaps, "그만큼 거래된 단지가 없습니다"
    return [(name, gap) for (name, _), gap in first_of(gaps, 1)]


def sizes_of_quarters(book: Book, year: int, gu: str) -> list[int]:
    return [len(book.live(f"{year}년 {quarter}분기", gu)) for quarter in (1, 2, 3, 4)]


@reads(
    "G09",
    YEAR,
    " ",
    GU,
    r"의 분기별 아파트 매매 건수는 각각 1년 전 같은 분기보다 몇 % 늘거나 줄었나요\? 1분기부터 4분기까지 분기마다 한 ",
    "행씩 적고, 줄었으면 음수로, ",
    TENTH,
)
def _(book: Book, year: str, gu: str) -> list[Row]:
    before, after = (sizes_of_quarters(book, y, gu) for y in (int(year) - 1, int(year)))
    return [(i, percent(b - a, a)) for i, (a, b) in enumerate(zip(before, after, strict=True), start=1)]


def places_of(book: Book, year: str) -> dict[str, int]:
    """한 해의 건수가 많은 순서로 세운 구의 자리. 건수가 같은 구가 있으면 자리가 정해지지 않는다."""
    sizes = counts(book.live(f"{year}년"), lambda deal: deal.gu)
    assert sorted(sizes) == GU_NAMES
    assert len(set(sizes.values())) == len(sizes), "건수가 같은 구가 있습니다"
    return {gu: place for place, gu in enumerate(sorted(sizes, key=sizes.__getitem__, reverse=True), start=1)}


def climbed(book: Book, first: str, last: str) -> dict[str, int]:
    before, after = places_of(book, first), places_of(book, last)
    return {gu: before[gu] - after[gu] for gu in GU_NAMES}


@reads(
    "G10",
    r"서울 25개 구를 한 해의 아파트 매매 건수가 많은 순서로 세울 때, (?P<first>\d{4})년보다 (?P<last>\d{4})년에 순위가 ",
    r"가장 많이 오른 구는 어디이고 몇 계단 올랐나요\? 구 이름과 오른 계단 수를 한 행에 적어 주세요\.",
)
def _(book: Book, first: str, last: str) -> list[Row]:
    assert int(first) < int(last)
    return first_of(climbed(book, first, last), 1)


@reads(
    "G11",
    WHEN,
    "에 ",
    GU,
    r"에서 거래된 아파트의 평균 거래금액을 법정동마다 구한 다음 그 동별 평균들의 평균을 내면 몇 만원인가요\? ",
    WHOLE,
)
def _(book: Book, when: str, gu: str) -> list[Row]:
    means = [mean(amounts(deals)) for deals in grouped(book.live(when, gu), dong_of).values()]
    shown = to_digits(mean([to_digits(value, 0) for value in means]), 0)
    assert abs(shown - mean(means)) <= Decimal("0.5"), "동별 평균을 먼저 반올림하면 다른 답이 됩니다"
    return [(mean(means),)]


def spread_over_months(book: Book, when: str, gu: str, value: Callable[[list[int]], Decimal]) -> Decimal:
    months = grouped(book.live(when, gu), month_of)
    assert len(months) == 12, "거래가 없는 달이 있습니다"
    values = [value(amounts(deals)) for deals in months.values()]
    return max(values) - min(values)


@reads(
    "G12",
    WHEN,
    " ",
    GU,
    r" 아파트의 거래금액 중앙값을 1월부터 12월까지 달마다 구하면, 중앙값이 가장 높은 달과 가장 낮은 달의 중앙값은 몇 ",
    r"만원 차이가 나나요\? ",
    TENTH,
)
def _(book: Book, when: str, gu: str) -> list[Row]:
    return [(spread_over_months(book, when, gu, middle),)]


def direct_shares(book: Book, when: str, gu: str) -> tuple[Decimal, Decimal]:
    """60㎡ 이하의 직거래 비율과 85㎡ 초과의 직거래 비율."""
    shares = []
    for part in (lambda deal: deal.area <= 60, lambda deal: deal.area > 85):
        deals = list(filter(part, book.live(when, gu)))
        direct = sum(map(is_direct, deals))
        assert direct, "직거래가 없는 면적대가 있습니다"
        shares.append(percent(direct, len(deals)))
    return shares[0], shares[1]


@reads(
    "G13",
    WHEN,
    " ",
    GU,
    r" 아파트 매매에서 전용면적 60㎡ 이하의 직거래 비율은 85㎡ 초과의 직거래 비율보다 몇 %포인트 높거나 낮은가요\? ",
    "낮으면 음수로, ",
    TENTH,
)
def _(book: Book, when: str, gu: str) -> list[Row]:
    small, large = direct_shares(book, when, gu)
    shown = to_digits(small, 1) - to_digits(large, 1)
    assert abs(shown - (small - large)) <= Decimal("0.05"), "두 비율을 먼저 반올림하면 다른 답이 됩니다"
    return [(small - large,)]


@reads(
    "G14",
    WHEN,
    "에 ",
    GU,
    r"에서 거래된 아파트 가운데, 그해 그 구에서 (?P<n>\d+)건 이상 거래된 단지의 거래는 몇 %를 차지하나요\? 거래 건수의 ",
    "비율로, ",
    TENTH,
)
def _(book: Book, when: str, gu: str, n: str) -> list[Row]:
    sizes = counts(book.live(when, gu), lambda deal: deal.seq).values()
    busy = [size for size in sizes if size >= int(n)]
    assert busy, "그만큼 거래된 단지가 없습니다"
    return [(percent(sum(busy), sum(sizes)),)]


def test_every_template_of_this_kind_has_a_reader() -> None:
    assert len(G) == 14
    assert sorted(READERS) == sorted(G)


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
    # 금액이 같은 거래와 건수가 같은 동을 어느 것부터 세어도 같은 답이어야 한다.
    with loaded(city.trades[::-1]) as other:
        assert set_problems(other.tool, list(questions.values())) == []


def mistaken(book: Book, template_id: str, mistake: str, said: dict[str, str]) -> list[Row]:
    """함정이 말하는 실수를 Python으로 저질러 낸 답. 해제와 면적의 실수는 거래 쪽을 바꿔서 따로 본다."""
    when, gu, year = said.get("when"), said.get("gu"), int(said.get("year") or 0)
    here = book.live(when, gu) if when else []
    match template_id, mistake:
        case "G01", "세 구를 합쳐 앞의 세 동을 뽑음":
            together = [deal for name in said["gus"].split(", ") for deal in book.live(when, name)]
            sizes = counts(together, lambda deal: (deal.gu, deal.dong))
            top = sorted(sizes, key=lambda place: (-sizes[place], place))[:3]
            return [(*place, sizes[place]) for place in sorted(top)]
        case "G02", "구가 아니라 서울 전체를 분모로 함":
            top = first_of(counts(here, dong_of), 3)
            return [(dong, percent(n, len(book.live(when)))) for dong, n in top]
        case "G02", "구 전체가 아니라 앞의 세 동을 더한 것을 분모로 함":
            top = first_of(counts(here, dong_of), 3)
            return [(dong, percent(n, sum(size for _, size in top))) for dong, n in top]
        case "G03", "건수가 적은 동부터 더함":
            sizes = sorted(counts(here, dong_of).values())
            goal = SHARES[said["share"]] * len(here)
            return [(next(i for i, n in enumerate(accumulate(sizes), start=1) if 100 * n >= goal),)]
        case "G03", "몫을 채우기 직전까지만 셈":
            return [(READERS["G03"][1](book, **said)[0][0] - 1,)]
        case "G04", _:
            tiles = 100 // int(said["share"])
            assert mistake == f"ntile({tiles})의 첫 묶음을 고름"
            # ntile은 나누어떨어지지 않으면 앞 묶음부터 한 건씩 더 넣는다.
            return [(mean(sorted(amounts(here), reverse=True)[: -(-len(here) // tiles)]),)]
        case "G05", "서울 전체가 아니라 그 구의 중앙값과 견줌":
            return [(percent(sum(price > middle(amounts(here)) for price in amounts(here)), len(here)),)]
        case "G05", "중앙값이 아니라 평균과 견줌":
            seoul = mean(amounts(book.live(when)))
            return [(percent(sum(price > seoul for price in amounts(here)), len(here)),)]
        case "G06", "그해의 달만 고른 뒤에 창을 만듦" | "그달과 앞뒤 한 달씩으로 창을 만듦":
            sizes = sizes_of_months(book, gu, year, 2)
            values = moving_averages(sizes[2:], 2, 0) if "그해" in mistake else moving_averages(sizes, 1, 1)[2:]
            by_month = {f"{year}{m:02d}": value for m, value in enumerate(values, start=1)}
            return first_of(by_month, 1, digits=1, lowest=said["word"] == "낮은")
        case "G07", "이어졌는지 보지 않고 늘어난 달을 모두 셈":
            return [(sum(after > before for before, after in pairwise(sizes_of_months(book, gu, year, 1))),)]
        case "G07", "1월을 앞 해 12월과 견주지 않음":
            return [(longest_run(sizes_of_months(book, gu, year, 0)),)]
        case "G08", _:
            assert mistake == f"{said['n']}건 조건을 빠뜨림"
            return [(name, gap) for (name, _), gap in first_of(price_gaps(filter(is_84, here), 1), 1)]
        case "G09", "1년 전이 아니라 바로 앞 분기와 견줌":
            sizes = [sizes_of_quarters(book, year - 1, gu)[-1], *sizes_of_quarters(book, year, gu)]
            return [(f"{year}-{i}", percent(b - a, a)) for i, (a, b) in enumerate(pairwise(sizes), start=1)]
        case "G09", "앞 해가 아니라 그해 건수로 나눔":
            before, after = (sizes_of_quarters(book, y, gu) for y in (year - 1, year))
            return [(i, percent(b - a, b)) for i, (a, b) in enumerate(zip(before, after, strict=True), start=1)]
        case "G10", "순위가 아니라 건수가 가장 많이 늘어난 구를 고름":
            more = {
                g: len(book.live(f"{said['last']}년", g)) - len(book.live(f"{said['first']}년", g)) for g in GU_NAMES
            }
            [(gu, _)] = first_of(more, 1)
            return [(gu, climbed(book, said["first"], said["last"])[gu])]
        case "G10", "순위의 숫자가 커진 구를 오른 것으로 봄":
            return first_of(climbed(book, said["last"], said["first"]), 1)
        case "G11", "동으로 나누지 않고 거래 전체를 평균함":
            return [(mean(amounts(here)),)]
        case "G12", "중앙값 대신 평균을 냄":
            return [(spread_over_months(book, when, gu, mean),)]
        case "G13", "%포인트가 아니라 몇 % 높은지로 답함":
            small, large = direct_shares(book, when, gu)
            return [(100 * (small - large) / large,)]
        case "G13", "빼는 차례를 바꿈":
            small, large = direct_shares(book, when, gu)
            return [(large - small,)]
        case "G14", _:
            sizes = counts(here, lambda deal: deal.seq).values()
            if mistake == "거래가 아니라 단지 수의 비율로 답함":
                return [(percent(sum(size >= int(said["n"]) for size in sizes), len(sizes)),)]
            assert mistake == f"꼭 {said['n']}건 거래된 단지를 빠뜨림"
            busier = [size for size in sizes if size > int(said["n"])]
            return [(percent(sum(busier), len(here)) if busier else None,)]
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
    seen, skipped = 0, []
    for question in (*questions.values(), *others):
        said = said_in(question, question.id)
        for trap in question.traps:
            seen += 1
            answer = replace(question, rows=city.tool.run(trap.sql).rows)
            try:
                if trap.mistake in books:
                    expected = recount(question, books[trap.mistake])
                else:
                    expected = mistaken(city.book, question.id, trap.mistake, said)
            except AssertionError as exc:
                if "그만큼 거래된 단지가 없습니다" in str(exc):
                    expected = []  # 면적을 잘못 골라 남은 단지가 없으면 SQL은 한 행도 내지 않는다
                elif "동률" in str(exc) or "먼저 반올림" in str(exc):
                    skipped.append(question.id)  # 정답은 버리는 규칙을 지났지만, 실수한 답은 거기에 걸릴 수 있다
                    continue
                else:
                    raise
            assert rows_differ(answer, expected) == [], f"{question.id} {trap.mistake}"
    assert seen == 7 * sum(TRAPS.values())
    assert len(skipped) < seen / 20, skipped


# 경계에 걸린 거래로만 만든 도시: 초안

# 초안을 보는 도시와 견주는 초안의 수(서로 다른 질문). 적지 않은 틀은 edges에서 열둘을 본다.
LOOKED_AT = {
    # 더해 온 건수가 정한 몫과 꼭 같은 곳이 드물어 더 많이 본다. crowded_edges에서는 동 하나로 절반이 찬다.
    "G03": (("edges", 150), ("crowded_edges", 12)),
    "G08": (("crowded_edges", 12),),
    # 두 해만 고르므로 질문이 모두 열다섯 가지이고, 그 가운데 2022년이 든 다섯은 버려진다.
    "G10": (("edges", 5),),
    # 동별 평균을 먼저 반올림하면 답이 달라지는 값이 드물어 더 많이 본다.
    "G11": (("edges", 40),),
    "G14": (("crowded_edges", 12),),
}


def drafts_of(city: City, template_id: str, seed: str = "경계") -> Iterator[Draft]:
    for attempt in range(1_000):
        try:
            yield G[template_id].fill(Draw(city.pool, seed, template_id, attempt))
        except Rejected:
            continue


def agrees(city: City, template_id: str, draft: Draft) -> bool:
    """버리는 규칙(함정과 최소 건수는 뺀 것)과 다시 세는 함수가 같은 말을 하는지 본다. 둘 다 버리면 False다."""
    said = said_in(draft, template_id)
    assert (draft.base is None) == (template_id not in BASES), template_id
    if draft.base is not None:
        assert city.pool.number(draft.base) == BASES[template_id](city.book, said), draft.question
    try:
        kept = settle(G[template_id], replace(draft, traps=[], min_base=0), city.pool, city.tool)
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


def smallest_month(book: Book, said: dict[str, str]) -> int:
    return min(map(len, grouped(book.live(said["when"], said["gu"]), month_of).values()))


def smallest_quarter(book: Book, said: dict[str, str]) -> int:
    year = int(said["year"])
    return min(*sizes_of_quarters(book, year - 1, said["gu"]), *sizes_of_quarters(book, year, said["gu"]))


def smaller_size(book: Book, said: dict[str, str]) -> int:
    areas = [deal.area for deal in book.live(said["when"], said["gu"])]
    return min(sum(area <= 60 for area in areas), sum(area > 85 for area in areas))


# 평균, 중앙값, 비율이 거래 몇 건에서 나왔는지. 여러 묶음에서 나왔으면 가장 적은 묶음의 수다.
BASES: dict[str, Callable[[Book, dict[str, str]], int]] = {
    **dict.fromkeys(
        ("G02", "G03", "G04", "G05", "G11", "G14"), lambda book, said: len(book.live(said["when"], said["gu"]))
    ),
    "G09": smallest_quarter,
    "G12": smallest_month,
    "G13": smaller_size,
}


@pytest.mark.parametrize(
    ("template_id", "town", "wanted"),
    [(template_id, *place) for template_id in sorted(G) for place in LOOKED_AT.get(template_id, (("edges", 12),))],
)
def test_sql_means_what_the_question_says(
    request: pytest.FixtureRequest, template_id: str, town: str, wanted: int
) -> None:
    city: City = request.getfixturevalue(town)
    verdicts: dict[str, bool] = {}
    for draft in drafts_of(city, template_id):
        if draft.question not in verdicts:
            verdicts[draft.question] = agrees(city, template_id, draft)
        if sum(verdicts.values()) == wanted:
            return
    raise AssertionError(f"견줄 수 있는 초안이 {sum(verdicts.values())}개뿐입니다")


# 틀의 성질

TRAPS = dict(zip(sorted(G), (2, 3, 2, 2, 3, 2, 2, 3, 3, 2, 2, 2, 3, 3), strict=True))
INT, TEXT, LABEL, WHOLE_NUMBER, TENTHS = (
    (Kind.INT, None),
    (Kind.TEXT, None),
    (Kind.LABEL, None),
    (Kind.REAL, 0),
    (Kind.REAL, 1),
)
COLUMNS = {
    "G01": (TEXT, TEXT, INT),
    "G02": (TEXT, TENTHS),
    "G03": (INT,),
    "G04": (WHOLE_NUMBER,),
    "G05": (TENTHS,),
    "G06": (TEXT, TENTHS),
    "G07": (INT,),
    "G08": (TEXT, INT),
    "G09": (LABEL, TENTHS),
    "G10": (TEXT, INT),
    "G11": (WHOLE_NUMBER,),
    "G12": (TENTHS,),
    "G13": (TENTHS,),
    "G14": (TENTHS,),
}


def test_status_rules_traps_and_columns_of_the_templates(questions: dict[str, Question]) -> None:
    for template_id, question in questions.items():
        assert question.id == template_id
        assert question.category == "여러 단계 계산"
        assert question.status is Status.ANSWERED
        assert question.row_order is RowOrder.GIVEN
        assert question.rules == ((LIVE_ONLY, WHOLE_AREA) if template_id == "G08" else (LIVE_ONLY,)), template_id
        assert len(question.traps) == TRAPS[template_id], template_id
        assert len({trap.mistake for trap in question.traps}) == len(question.traps)
        assert tuple((column.kind, column.digits) for column in question.columns) == COLUMNS[template_id]


def test_question_text_says_how_it_is_graded(questions: dict[str, Question]) -> None:
    for template_id, question in questions.items():
        text = question.question
        digits = {column.digits for column in question.columns if column.kind is Kind.REAL}
        assert (0 in digits) == ("정수로 반올림" in text), template_id
        assert (1 in digits) == ("소수 첫째 자리까지 반올림" in text), template_id
        assert (len(question.rows) > 1) == ("한 행씩" in text or "3곳을" in text), template_id
        # 값이 음수가 될 수 있는 것은 부호를 말한다. G10은 오른 구만 묻고 G12는 높은 쪽에서 낮은 쪽을 뺀다.
        assert ("음수로" in text) == (template_id in ("G09", "G13")), template_id


def test_sql_has_nothing_that_changes_between_databases(questions: dict[str, Question]) -> None:
    for template_id, question in questions.items():
        for sql in (question.sql, *(trap.sql for trap in question.traps)):
            assert sql is not None
            assert "trade_id" not in sql, template_id
            assert "interval" not in sql.lower(), template_id
            if len(question.rows) > 1:
                assert "ORDER BY" in sql.rsplit("\nFROM ", 1)[1], template_id


# 묻는 해. 1년 전과 견주거나 창에 앞 해의 달이 드는 틀은 2021년부터, 거래유형을 쓰는 틀은 2022년부터 묻는다.
FIRST_ASKED = {**dict.fromkeys(G, 2020), **dict.fromkeys(("G06", "G07", "G09"), 2021), "G13": 2022}


@pytest.mark.parametrize("template_id", sorted(G))
def test_templates_ask_only_where_there_are_values(city: City, template_id: str) -> None:
    asked = set()
    for draft in drafts_of(city, template_id, "기간"):
        said = said_in(draft, template_id)
        if template_id == "G10":
            asked.update((int(said["first"]), int(said["last"])))
        else:
            asked.add(int(said["year"]) if "year" in said else days_of(said["when"])[0].year)
    assert asked == set(range(FIRST_ASKED[template_id], 2026))


def test_choices_of_the_templates_all_appear(city: City) -> None:
    # 질문이 고르는 말과 수. 하나라도 빠지면 그 갈래의 SQL을 위의 시험들이 보지 못한다.
    wanted = {
        ("G03", "share"): {"절반", "80%"},
        ("G04", "share"): {"5", "10", "20"},
        ("G06", "word"): {"높은", "낮은"},
        ("G08", "n"): {"10", "20", "30"},
        ("G14", "n"): {"20", "30", "50"},
    }
    for (template_id, name), values in wanted.items():
        assert {said_in(draft, template_id)[name] for draft in drafts_of(city, template_id)} == values
