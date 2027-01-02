"""질문 글만 읽고, SQL 없이 답을 다시 계산한다.

문항의 정답은 정답 SQL의 결과다. 그 SQL이 질문과 다른 뜻이면 정답도 함께 틀린다. 여기서는 질문 글을 정규식으로
읽고 거래 목록을 Python으로 세어 같은 답이 나오는지 본다. 같은 실수를 되풀이하지 않게 틀(questions/templates/)과
그 SQL 조각은 부르지 않는다. 단지도 파일의 단지 번호가 아니라 질문에 적힌 이름으로 찾는다.

테스트는 가짜 도시(fake_city.py)의 거래로 견준다. 굳힌 문항은 원본 XML로 견준다. XML도 적재 코드(parse.py)를
거치지 않고 여기서 따로 읽는다.

    uv run python tests/recount.py    # data/raw/와 questions/v0.2/만 읽는다. DB와 네트워크를 쓰지 않는다

여기의 정규식은 v0.2 세트의 것이다. v0.3 세트는 recount_v03.py로 견준다. 거래 장부와 XML 읽기는 함께 쓴다.

질문 글을 고치면 여기의 정규식도 함께 고쳐야 한다. 읽지 못하는 글이 나오면 넘어가지 않고 멈춘다. 답이 맞아도 물을
수 없는 질문(고를 것이 하나뿐인 순위, 처음부터 적었던 구에 '언제 떨어졌는지' 묻기)이면 AssertionError로 알린다.
"""

from __future__ import annotations

import argparse
import re
import sys
import xml.etree.ElementTree as ET
from calendar import monthrange
from collections import Counter, defaultdict
from collections.abc import Callable, Container, Iterable, Iterator, Sequence
from datetime import date
from decimal import Decimal, localcontext
from itertools import accumulate, pairwise
from pathlib import Path
from statistics import median
from typing import Any, NamedTuple

from real_estate_qa_agent import paths
from real_estate_qa_agent.answer import Status
from real_estate_qa_agent.parse import Trade  # 형 표시에만 쓴다. 원본 XML은 parse.py로 읽지 않는다
from real_estate_qa_agent.questions import SPLITS, questions_dir, questions_path
from real_estate_qa_agent.questions.spec import Kind, Question, load_questions
from real_estate_qa_agent.regions import SEOUL_GU

Row = tuple[Any, ...]


class Deal(NamedTuple):
    """신고된 거래 한 건에서 문항이 묻는 항목."""

    gu: str
    dong: str
    seq: str
    name: str
    day: date
    amount: int  # 만원
    area: Decimal
    floor: int
    built: int
    how: str | None  # 거래유형
    agent: str | None  # 중개사 소재지
    seller: str | None
    buyer: str | None
    registered: date | None
    cancelled: date | None  # 해제사유발생일. 해제되지 않았으면 None
    leased: bool  # 토지임대부 아파트


class Book:
    """거래 장부. 구마다 나눠 두고 조건에 맞는 거래를 골라 준다."""

    def __init__(self, deals: Iterable[Deal]) -> None:
        self._by_gu: dict[str, list[Deal]] = defaultdict(list)
        for deal in deals:
            self._by_gu[deal.gu].append(deal)

    def every(self, when: str | None = None, gu: str | None = None, dong: str | None = None) -> list[Deal]:
        """해제된 거래까지 든 목록."""
        deals = self._by_gu[gu] if gu else [deal for part in self._by_gu.values() for deal in part]
        if when:
            first, last = days_of(when)
            deals = [deal for deal in deals if first <= deal.day <= last]
        return [deal for deal in deals if dong is None or deal.dong == dong]

    def live(self, when: str | None = None, gu: str | None = None, dong: str | None = None) -> list[Deal]:
        """해제된 거래를 뺀 목록."""
        return [deal for deal in self.every(when, gu, dong) if deal.cancelled is None]

    def complex(self, gu: str, dong: str, called: str, *, squeezed: bool = False) -> str:
        """그 동에서 이름에 called가 든 단지의 번호. 하나로 정해지지 않으면 멈춘다."""
        names = {(deal.seq, deal.name) for deal in self.every(gu=gu, dong=dong)}
        if squeezed:
            names = {(seq, re.sub(r"\(.*?\)|\s", "", name)) for seq, name in names}
        found = {seq for seq, name in names if called in name}
        assert len(found) == 1, f"{gu} {dong}에서 '{called}'(이)라는 이름으로 찾은 단지가 {len(found)}곳입니다"
        return found.pop()

    def of_complex(self, gu: str, dong: str, called: str, when: str) -> list[Deal]:
        seq = self.complex(gu, dong, called)
        return [deal for deal in self.live(when, gu, dong) if deal.seq == seq]


def days_of(when: str) -> tuple[date, date]:
    """'2024년', '2024년 3월', '2024년 2분기', '2024년 상반기', '2020년부터 2025년까지'의 첫날과 마지막 날."""
    if several := re.fullmatch(r"(\d{4})년부터 (\d{4})년까지", when):
        return date(int(several[1]), 1, 1), date(int(several[2]), 12, 31)
    found = re.fullmatch(r"(\d{4})년(?: (?:(\d{1,2})월|(\d)분기|(상|하)반기))?", when)
    assert found, f"기간을 읽지 못했습니다: {when}"
    year = int(found[1])
    first, last = 1, 12
    if found[2]:
        first = last = int(found[2])
    elif found[3]:
        first, last = {"1": (1, 3), "2": (4, 6), "3": (7, 9), "4": (10, 12)}[found[3]]
    elif found[4]:
        first, last = {"상": (1, 6), "하": (7, 12)}[found[4]]
    return date(year, first, 1), date(year, last, monthrange(year, last)[1])


# 계산


def mean(values: Iterable[int | Decimal]) -> Decimal:
    values = list(values)
    return Decimal(sum(values)) / len(values)


def middle(values: Iterable[int]) -> Decimal:
    return Decimal(median(sorted(values)))


def percent(part: int, whole: int) -> Decimal:
    return Decimal(100 * part) / whole


def amounts(deals: Iterable[Deal]) -> list[int]:
    return [deal.amount for deal in deals]


def grouped[K](deals: Iterable[Deal], key: Callable[[Deal], K]) -> dict[K, list[Deal]]:
    groups: dict[K, list[Deal]] = defaultdict(list)
    for deal in deals:
        groups[key(deal)].append(deal)
    return groups


def leaders[K](values: dict[K, Any], n: int, *, digits: int = 0, lowest: bool = False) -> list[tuple[K, Any]]:
    """값이 큰 순서로 n개. n번째까지, 그리고 그다음과도 질문의 자릿수에서 값이 달라야 한다."""
    order = sorted(values.items(), key=lambda pair: pair[1], reverse=not lowest)
    for (_, a), (_, b) in pairwise(order[: n + 1]):
        assert round(Decimal(a), digits) != round(Decimal(b), digits), f"순위에 동률이 있습니다: {a}, {b}"
    return order[:n]


def month_of(deal: Deal) -> str:
    return f"{deal.day.year}{deal.day.month:02d}"


def is_direct(deal: Deal) -> bool:
    return deal.how == "직거래"


def is_large(deal: Deal) -> bool:
    return deal.area > 135


# 질문 글. 틀마다 정규식 하나와 그 뜻대로 세는 함수 하나를 둔다

ALL_YEARS = "2020년부터 2025년까지"

Recount = Callable[..., list[Row]]
READERS: dict[str, tuple[re.Pattern[str], Recount]] = {}

GU = r"(?P<gu>[가-힣]+구)"
DONG = r"(?P<dong>[가-힣0-9]+)"
APT = r"'(?P<apt>[^']+)'"
WHEN = r"(?P<when>\d{4}년(?: (?:\d{1,2}월|\d분기|[상하]반기))?)"
YEAR = r"(?P<year>\d{4})년"
WHOLE = r"정수로 반올림해 주세요\."
TENTH = r"소수 첫째 자리까지 반올림해 주세요\."


def reads(template_id: str, *parts: str) -> Callable[[Recount], Recount]:
    def register(recount: Recount) -> Recount:
        assert template_id not in READERS
        READERS[template_id] = (re.compile("".join(parts)), recount)
        return recount

    return register


# A. 단순 집계


@reads("A01", GU, "에서 ", WHEN, r"에 계약된 아파트 매매는 모두 몇 건인가요\?")
def _(book: Book, gu: str, when: str) -> list[Row]:
    return [(len(book.live(when, gu)),)]


@reads("A02", WHEN, r"에 서울 전체에서 계약된 아파트 매매는 몇 건인가요\?")
def _(book: Book, when: str) -> list[Row]:
    return [(len(book.live(when)),)]


@reads("A03", WHEN, " ", GU, r" 아파트의 평균 거래금액은 몇 만원인가요\? ", WHOLE)
def _(book: Book, when: str, gu: str) -> list[Row]:
    return [(mean(amounts(book.live(when, gu))),)]


@reads("A04", WHEN, "에 ", GU, r"에서 거래된 아파트의 거래금액 중앙값은 몇 만원인가요\? ", WHOLE)
def _(book: Book, when: str, gu: str) -> list[Row]:
    return [(middle(amounts(book.live(when, gu))),)]


@reads("A05", WHEN, "에 ", GU, r"에서 계약된 아파트 가운데 가장 비싼 거래의 금액은 몇 만원인가요\?")
def _(book: Book, when: str, gu: str) -> list[Row]:
    return [(max(amounts(book.live(when, gu))),)]


@reads(
    "A06",
    WHEN,
    " ",
    GU,
    r" 아파트 거래의 최저 금액과 최고 금액은 각각 몇 만원인가요\? 두 값을 한 행에 적어 주세요\.",
)
def _(book: Book, when: str, gu: str) -> list[Row]:
    prices = amounts(book.live(when, gu))
    return [(min(prices), max(prices))]


@reads("A07", WHEN, "에 ", GU, " ", DONG, r"에서는 아파트가 몇 건 거래됐나요\?")
def _(book: Book, when: str, gu: str, dong: str) -> list[Row]:
    return [(len(book.live(when, gu, dong)),)]


@reads(
    "A08",
    YEAR,
    r"과 (?P<second>\d{4})년 두 해 동안 ",
    GU,
    " ",
    DONG,
    r"에서 거래된 아파트의 평균 전용면적은 몇 ㎡인가요\? ",
    TENTH,
)
def _(book: Book, year: str, second: str, gu: str, dong: str) -> list[Row]:
    deals = book.live(f"{year}년", gu, dong) + book.live(f"{second}년", gu, dong)
    return [(mean(deal.area for deal in deals),)]


@reads("A09", WHEN, r" 서울 아파트 매매의 거래금액을 모두 더하면 몇 억원인가요\? ", WHOLE)
def _(book: Book, when: str) -> list[Row]:
    return [(Decimal(sum(amounts(book.live(when)))) / 10_000,)]


@reads("A10", GU, " ", DONG, "의 ", APT, " 단지는 ", WHEN, r"에 몇 건 거래됐나요\?")
def _(book: Book, gu: str, dong: str, apt: str, when: str) -> list[Row]:
    return [(len(book.of_complex(gu, dong, apt, when)),)]


@reads(
    "A11",
    GU,
    " ",
    DONG,
    r" (?P<apt>\S+?)(?: 아파트)?에서 (?P<when>2020년부터 2025년까지) 나온 가장 높은 거래금액은 몇 만원인가요\?",
)
def _(book: Book, gu: str, dong: str, apt: str, when: str) -> list[Row]:
    seq = book.complex(gu, dong, apt, squeezed=True)
    return [(max(deal.amount for deal in book.live(when, gu, dong) if deal.seq == seq),)]


@reads(
    "A12",
    WHEN,
    " ",
    GU,
    r" 아파트의 ㎡당 거래금액은 평균 몇 만원인가요\? 거래마다 거래금액을 전용면적으로 나눈 뒤 평균하고, ",
    TENTH,
)
def _(book: Book, when: str, gu: str) -> list[Row]:
    return [(mean(deal.amount / deal.area for deal in book.live(when, gu)),)]


@reads("A13", WHEN, "에 ", GU, r"에서 매매가 한 건이라도 있었던 아파트 단지는 모두 몇 곳인가요\?")
def _(book: Book, when: str, gu: str) -> list[Row]:
    return [(len({deal.seq for deal in book.live(when, gu)}),)]


@reads("A14", WHEN, "에 ", GU, r"에서 거래된 아파트 가운데 가장 오래된 아파트는 몇 년에 지어졌나요\?")
def _(book: Book, when: str, gu: str) -> list[Row]:
    return [(min(deal.built for deal in book.live(when, gu)),)]


# B. 조건 조합


@reads("B01", WHEN, "에 ", GU, r"에서 전용 (?P<size>\d+)㎡ 아파트는 몇 건 거래됐나요\?")
def _(book: Book, when: str, gu: str, size: str) -> list[Row]:
    return [(sum(int(deal.area) == int(size) for deal in book.live(when, gu)),)]


@reads("B02", WHEN, "에 ", GU, r"에서 전용면적이 60㎡ 이하이고 (?P<floor>\d+)층 이상인 아파트는 몇 건 거래됐나요\?")
def _(book: Book, when: str, gu: str, floor: str) -> list[Row]:
    return [(sum(deal.area <= 60 and deal.floor >= int(floor) for deal in book.live(when, gu)),)]


@reads("B03", WHEN, "에 ", GU, r"에서 거래된 전용면적 85㎡ 초과 아파트의 평균 거래금액은 몇 만원인가요\? ", WHOLE)
def _(book: Book, when: str, gu: str) -> list[Row]:
    return [(mean(deal.amount for deal in book.live(when, gu) if deal.area > 85),)]


@reads(
    "B04",
    GU,
    "에서 ",
    WHEN,
    r"에 거래된 아파트 가운데 (?P<built>\d{4})년 이후\((?P=built)년 포함\)에 지어진 것만 보면 거래금액 중앙값은 "
    r"몇 만원인가요\? ",
    WHOLE,
)
def _(book: Book, gu: str, when: str, built: str) -> list[Row]:
    return [(middle(deal.amount for deal in book.live(when, gu) if deal.built >= int(built)),)]


@reads("B05", WHEN, "에 ", GU, r"에서 직거래로 팔린 아파트는 몇 건인가요\?")
def _(book: Book, when: str, gu: str) -> list[Row]:
    return [(sum(map(is_direct, book.live(when, gu))),)]


@reads(
    "B06",
    WHEN,
    r"에 서울에서 (?P<who>법인|공공기관)이 (?P<did>산|판) 아파트는 몇 건이고, 평균 거래금액은 몇 만원인가요\? "
    r"평균은 정수로 반올림하고, 두 값을 한 행에 적어 주세요\.",
)
def _(book: Book, when: str, who: str, did: str) -> list[Row]:
    deals = [deal for deal in book.live(when) if who == (deal.buyer if did == "산" else deal.seller)]
    return [(len(deals), mean(amounts(deals)))]


@reads(
    "B07",
    WHEN,
    " ",
    GU,
    r"에서 거래금액이 (?P<low>\d+)억원 이상 (?P<high>\d+)억원 미만인 아파트 매매는 몇 건인가요\?",
)
def _(book: Book, when: str, gu: str, low: str, high: str) -> list[Row]:
    return [(sum(int(low) <= Decimal(deal.amount) / 10_000 < int(high) for deal in book.live(when, gu)),)]


@reads(
    "B08",
    WHEN,
    "에 ",
    GU,
    " ",
    DONG,
    r"에서 거래된 전용 (?P<size>\d+)㎡ 아파트의 평균 거래금액은 몇 만원인가요\? ",
    WHOLE,
)
def _(book: Book, when: str, gu: str, dong: str, size: str) -> list[Row]:
    return [(mean(deal.amount for deal in book.live(when, gu, dong) if int(deal.area) == int(size)),)]


@reads(
    "B09",
    WHEN,
    " ",
    GU,
    r" 아파트 매매 가운데 (?P<floors>1층|1층부터 3층까지의|20층 이상) 거래는 몇 퍼센트인가요\? ",
    TENTH,
)
def _(book: Book, when: str, gu: str, floors: str) -> list[Row]:
    wanted = {"1층": range(1, 2), "1층부터 3층까지의": range(1, 4), "20층 이상": range(20, 1_000)}[floors]
    deals = book.live(when, gu)
    return [(percent(sum(deal.floor in wanted for deal in deals), len(deals)),)]


@reads(
    "B10",
    WHEN,
    "에 ",
    GU,
    r"에서 거래된 전용면적 60㎡ 초과 85㎡ 이하, (?P<floor>\d+)층 이상 아파트의 최고 거래금액은 몇 만원인가요\?",
)
def _(book: Book, when: str, gu: str, floor: str) -> list[Row]:
    return [(max(d.amount for d in book.live(when, gu) if 60 < d.area <= 85 and d.floor >= int(floor)),)]


@reads("B11", WHEN, "에 ", GU, r"에서 전용면적이 (?P<size>\d+)평 이상인 아파트는 몇 건 거래됐나요\?")
def _(book: Book, when: str, gu: str, size: str) -> list[Row]:
    return [(sum(deal.area >= int(size) * Decimal("3.3058") for deal in book.live(when, gu)),)]


@reads(
    "B12",
    GU,
    " ",
    DONG,
    " ",
    APT,
    r" 단지의 전용 (?P<size>\d+)㎡는 ",
    WHEN,
    r"에 평균 몇 만원에 거래됐나요\? ",
    WHOLE,
)
def _(book: Book, gu: str, dong: str, apt: str, size: str, when: str) -> list[Row]:
    return [(mean(d.amount for d in book.of_complex(gu, dong, apt, when) if int(d.area) == int(size)),)]


@reads(
    "B13",
    WHEN,
    " ",
    GU,
    r" 아파트 매매 가운데 중개사 소재지에 (?P<place>서울 [가-힣]+구)가 들어 있는 거래는 몇 건인가요\? "
    r"소재지가 두 곳 이상 적힌 거래도 셉니다\.",
)
def _(book: Book, when: str, gu: str, place: str) -> list[Row]:
    # 여러 곳이면 쉼표로 이어진 것도, 빈칸으로만 이어진 것도 있다('서울 양천구 서울 영등포구').
    return [(sum(place in re.findall(r"서울 [가-힣]+구", deal.agent or "") for deal in book.live(when, gu)),)]


@reads("B14", WHEN, "에 ", GU, r"에서 직거래로 팔린 전용면적 135㎡ 초과 아파트는 몇 건인가요\?")
def _(book: Book, when: str, gu: str) -> list[Row]:
    direct, large = ([d for d in book.live(when, gu) if test(d)] for test in (is_direct, is_large))
    assert direct and large, "그달 그 구에 직거래나 135㎡ 초과 거래가 하나도 없습니다"
    return [(sum(deal in large for deal in direct),)]


# C. 순위와 비교


def counts[K](deals: Iterable[Deal], key: Callable[[Deal], K]) -> dict[K, int]:
    return dict(Counter(key(deal) for deal in deals))


def means[K](deals: Iterable[Deal], key: Callable[[Deal], K]) -> dict[K, Decimal]:
    return {name: mean(amounts(group)) for name, group in grouped(deals, key).items()}


@reads(
    "C01",
    WHEN,
    r"에 아파트 매매 건수가 가장 많았던 구 (?P<n>\d)곳을 많은 순서로 알려 주세요\. 구 이름과 건수를 적어 주세요\.",
)
def _(book: Book, when: str, n: str) -> list[Row]:
    return leaders(counts(book.live(when), lambda deal: deal.gu), int(n))


@reads(
    "C02",
    WHEN,
    "에 ",
    GU,
    r"에서 아파트 매매가 가장 많았던 법정동 3곳을 많은 순서로 알려 주세요\. 동 이름과 건수를 적어 주세요\.",
)
def _(book: Book, when: str, gu: str) -> list[Row]:
    return leaders(counts(book.live(when, gu), lambda deal: deal.dong), 3)


@reads(
    "C03",
    WHEN,
    "에 ",
    GU,
    r"에서 가장 많이 거래된 아파트 단지 (?P<n>\d)곳을 많은 순서로 알려 주세요\. 단지명과 건수를 적어 주세요\.",
)
def _(book: Book, when: str, gu: str, n: str) -> list[Row]:
    top = leaders(counts(book.live(when, gu), lambda deal: (deal.seq, deal.name)), int(n))
    return [(name, count) for (_, name), count in top]


@reads(
    "C04",
    WHEN,
    r"에 아파트 평균 거래금액이 가장 (?P<word>높은|낮은) 구는 어디이고, 그 평균은 몇 만원인가요\? ",
    WHOLE,
    r" 구 이름과 평균을 한 행에 적어 주세요\.",
)
def _(book: Book, when: str, word: str) -> list[Row]:
    return leaders(means(book.live(when), lambda deal: deal.gu), 1, lowest=word == "낮은")


@reads(
    "C05",
    WHEN,
    r"에 (?P<one>[가-힣]+구)와 (?P<other>[가-힣]+구) 가운데 아파트 매매가 더 많았던 곳은 어디이고, 몇 건 더 많았나요\? "
    r"구 이름과 건수 차이를 한 행에 적어 주세요\.",
)
def _(book: Book, when: str, one: str, other: str) -> list[Row]:
    n = {gu: len(book.live(when, gu)) for gu in (one, other)}
    return [(leaders(n, 1)[0][0], abs(n[one] - n[other]))]


@reads(
    "C06",
    WHEN,
    r" (?P<one>[가-힣]+구)와 (?P<other>[가-힣]+구)의 전용 84㎡ 아파트 거래금액 중앙값은 몇 만원 차이가 나나요\? "
    r"큰 값에서 작은 값을 빼고 ",
    WHOLE,
)
def _(book: Book, when: str, one: str, other: str) -> list[Row]:
    a, b = (middle(deal.amount for deal in book.live(when, gu) if int(deal.area) == 84) for gu in (one, other))
    return [(abs(a - b),)]


@reads(
    "C07",
    WHEN,
    "에 ",
    GU,
    r"에서 거래된 아파트 단지마다 최고 거래금액을 구해 높은 순서로 3곳을 알려 주세요\. "
    r"단지명과 최고 거래금액\(만원\)을 적어 주세요\.",
)
def _(book: Book, when: str, gu: str) -> list[Row]:
    groups = grouped(book.live(when, gu), lambda deal: (deal.seq, deal.name))
    top = leaders({key: max(amounts(group)) for key, group in groups.items()}, 3)
    return [(name, highest) for (_, name), highest in top]


@reads("C08", WHEN, r"에 서울 25개 구를 아파트 매매 건수가 많은 순서로 세우면 ", GU, r"는 몇 번째인가요\?")
def _(book: Book, when: str, gu: str) -> list[Row]:
    n = counts(book.live(when), lambda deal: deal.gu)
    assert len(n) == 25 and list(n.values()).count(n[gu]) == 1
    return [(sorted(n.values(), reverse=True).index(n[gu]) + 1,)]


@reads(
    "C09",
    WHEN,
    "에 ",
    GU,
    r"에서 아파트가 30건 이상 거래된 법정동 가운데 ㎡당 거래금액의 평균이 가장 높은 동은 어디이고, 그 평균은 몇 "
    r"만원인가요\? 거래마다 거래금액을 전용면적으로 나눈 값의 평균이고, ",
    TENTH,
    r" 동 이름과 평균을 한 행에 적어 주세요\.",
)
def _(book: Book, when: str, gu: str) -> list[Row]:
    groups = grouped(book.live(when, gu), lambda deal: deal.dong)
    unit = {dong: mean(d.amount / d.area for d in group) for dong, group in groups.items() if len(group) >= 30}
    assert len(unit) >= 2, "30건 이상 거래된 동이 하나뿐입니다"
    return leaders(unit, 1, digits=1)


@reads(
    "C10",
    WHEN,
    r" 아파트 매매 가운데 직거래의 비율이 가장 높은 구 3곳을 높은 순서로 알려 주세요\. "
    r"구 이름과 비율\(%, 소수 첫째 자리까지 반올림\)을 적어 주세요\.",
)
def _(book: Book, when: str) -> list[Row]:
    groups = grouped(book.live(when), lambda deal: deal.gu)
    ratio = {gu: percent(sum(map(is_direct, group)), len(group)) for gu, group in groups.items()}
    return leaders(ratio, 3, digits=1)


@reads(
    "C11",
    YEAR,
    r" 아파트 매매 건수가 전년보다 가장 큰 비율로 늘어난 구는 어디이고, 몇 퍼센트 늘었나요\? ",
    TENTH,
    r" 구 이름과 증가율을 한 행에 적어 주세요\.",
)
def _(book: Book, year: str) -> list[Row]:
    before = counts(book.live(f"{int(year) - 1}년"), lambda deal: deal.gu)
    after = counts(book.live(f"{year}년"), lambda deal: deal.gu)
    top = leaders({gu: percent(after[gu] - n, n) for gu, n in before.items()}, 1, digits=1)
    assert top[0][1] > 0, "늘어난 구가 없습니다"
    return top


@reads("C12", WHEN, r"에 아파트 평균 거래금액이 서울 전체 거래의 평균보다 높은 구는 몇 곳인가요\?")
def _(book: Book, when: str) -> list[Row]:
    deals = book.live(when)
    whole = mean(amounts(deals))
    return [(sum(value > whole for value in means(deals, lambda deal: deal.gu).values()),)]


@reads(
    "C13",
    WHEN,
    r"에 거래된 아파트의 평균 전용면적이 큰 순서로 (?P<gus>[가-힣]+구, [가-힣]+구, [가-힣]+구)를 줄 세워 주세요\. "
    r"구 이름과 평균 전용면적\(㎡, 소수 첫째 자리까지 반올림\)을 적어 주세요\.",
)
def _(book: Book, when: str, gus: str) -> list[Row]:
    return leaders({gu: mean(deal.area for deal in book.live(when, gu)) for gu in gus.split(", ")}, 3, digits=1)


@reads(
    "C14",
    GU,
    " ",
    DONG,
    r"의 '(?P<one>[^']+)' 단지와 '(?P<other>[^']+)' 단지 가운데 ",
    WHEN,
    r" 평균 거래금액이 더 높은 곳은 어디이고, 그 평균은 몇 만원인가요\? ",
    WHOLE,
    r" 단지명과 평균을 한 행에 적어 주세요\.",
)
def _(book: Book, gu: str, dong: str, one: str, other: str, when: str) -> list[Row]:
    deals = {name: book.of_complex(gu, dong, name, when) for name in (one, other)}
    return leaders({group[0].name: mean(amounts(group)) for group in deals.values()}, 1)


# D. 시계열


def by_month(deals: Iterable[Deal]) -> dict[str, list[Deal]]:
    return dict(sorted(grouped(deals, month_of).items()))


def by_year(deals: Iterable[Deal]) -> dict[int, list[Deal]]:
    return dict(sorted(grouped(deals, lambda deal: deal.day.year).items()))


@reads("D01", WHEN, " ", GU, r"의 월별 아파트 매매 건수를 1월부터 12월까지 달마다 한 행씩 알려 주세요\.")
def _(book: Book, when: str, gu: str) -> list[Row]:
    return [(month, len(group)) for month, group in by_month(book.live(when, gu)).items()]


@reads("D02", GU, r"의 아파트 매매 건수를 (?P<when>2020년부터 2025년까지) 해마다 한 행씩 알려 주세요\.")
def _(book: Book, gu: str, when: str) -> list[Row]:
    return [(year, len(group)) for year, group in by_year(book.live(when, gu)).items()]


@reads(
    "D03",
    YEAR,
    " ",
    GU,
    r" 아파트의 평균 거래금액을 1분기부터 4분기까지 분기마다 한 행씩 알려 주세요\. 단위는 만원이고 ",
    WHOLE,
)
def _(book: Book, year: str, gu: str) -> list[Row]:
    return [(q, mean(amounts(book.live(f"{year}년 {q}분기", gu)))) for q in (1, 2, 3, 4)]


@reads(
    "D04",
    WHEN,
    "에 ",
    GU,
    r"에서 아파트 매매가 가장 많았던 달은 몇 월이고 몇 건이었나요\? 달은 1부터 12까지의 숫자로, 건수와 함께 한 행에 "
    r"적어 주세요\.",
)
def _(book: Book, when: str, gu: str) -> list[Row]:
    return leaders(counts(book.live(when, gu), lambda deal: deal.day.month), 1)


@reads(
    "D05",
    YEAR,
    " ",
    GU,
    r"의 아파트 매매 건수는 전년보다 몇 퍼센트 늘거나 줄었나요\? 줄었으면 음수로, ",
    TENTH,
)
def _(book: Book, year: str, gu: str) -> list[Row]:
    before, after = (len(book.live(f"{y}년", gu)) for y in (int(year) - 1, year))
    return [(percent(after - before, before),)]


@reads(
    "D06",
    GU,
    r"에서 (?P<when>2021년부터 2025년까지) 해마다 가장 비싸게 거래된 아파트의 금액을 연도순으로 한 행씩 알려 주세요\. "
    r"단위는 만원입니다\.",
)
def _(book: Book, gu: str, when: str) -> list[Row]:
    return [(year, max(amounts(group))) for year, group in by_year(book.live(when, gu)).items()]


@reads(
    "D07",
    WHEN,
    r" 서울 전체의 전용 (?P<size>\d+)㎡ 아파트 거래금액 중앙값을 달마다 한 행씩, 이른 달부터 알려 주세요\. "
    r"단위는 만원이고 ",
    WHOLE,
)
def _(book: Book, when: str, size: str) -> list[Row]:
    deals = [deal for deal in book.live(when) if int(deal.area) == int(size)]
    return [(month, middle(amounts(group))) for month, group in by_month(deals).items()]


@reads(
    "D08",
    GU,
    " ",
    DONG,
    " ",
    APT,
    r" 단지의 평균 거래금액을 (?P<when>\d{4}년부터 \d{4}년까지) 해마다 한 행씩 알려 주세요\. 단위는 만원이고 ",
    WHOLE,
)
def _(book: Book, gu: str, dong: str, apt: str, when: str) -> list[Row]:
    return [(year, mean(amounts(g))) for year, g in by_year(book.of_complex(gu, dong, apt, when)).items()]


@reads("D09", WHEN, "에 ", GU, r"에서는 한 달에 평균 몇 건의 아파트 매매가 있었나요\? ", TENTH)
def _(book: Book, when: str, gu: str) -> list[Row]:
    return [(Decimal(len(book.live(when, gu))) / 12,)]


@reads(
    "D10",
    "2020년 1월부터 2025년 12월까지 ",
    GU,
    r"에서 한 달 아파트 매매가 (?P<n>\d+)건을 넘은 달은 몇 달인가요\?",
)
def _(book: Book, gu: str, n: str) -> list[Row]:
    over = [len(group) > int(n) for group in by_month(book.live(ALL_YEARS, gu)).values()]
    assert not all(over), "모든 달이 넘습니다"
    return [(sum(over),)]


@reads(
    "D11",
    YEAR,
    " ",
    GU,
    r"의 하반기 아파트 평균 거래금액은 상반기보다 몇 퍼센트 높거나 낮은가요\? 낮으면 음수로, ",
    TENTH,
)
def _(book: Book, year: str, gu: str) -> list[Row]:
    first, second = (mean(amounts(book.live(f"{year}년 {half}반기", gu))) for half in "상하")
    return [(100 * second / first - 100,)]


@reads(
    "D12",
    YEAR,
    r" (?P<month>\d{1,2})월 ",
    GU,
    r"의 아파트 매매는 1년 전 같은 달보다 몇 건 많거나 적었나요\? 적었으면 음수로 적어 주세요\.",
)
def _(book: Book, year: str, month: str, gu: str) -> list[Row]:
    before, after = (len(book.live(f"{y}년 {month}월", gu)) for y in (int(year) - 1, year))
    return [(after - before,)]


@reads(
    "D13",
    "2020년 1월부터 볼 때 ",
    GU,
    r"의 한 달 아파트 매매가 처음으로 (?P<n>\d+)건 아래로 떨어진 계약월은 언제인가요\? "
    r"202001처럼 여섯 자리로 적어 주세요\.",
)
def _(book: Book, gu: str, n: str) -> list[Row]:
    sizes = {month: len(group) for month, group in by_month(book.live(gu=gu)).items()}
    assert all(sizes[month] >= int(n) for month in ("202001", "202002", "202003")), "처음부터 그보다 적습니다"
    return [(next(month for month, size in sizes.items() if size < int(n)),)]


@reads(
    "D14",
    WHEN,
    " ",
    GU,
    r"의 아파트 매매 누적 건수를 1월부터 12월까지 달마다 한 행씩 알려 주세요\. "
    r"누적 건수는 1월부터 그달까지 더한 건수입니다\.",
)
def _(book: Book, when: str, gu: str) -> list[Row]:
    months = by_month(book.live(when, gu))
    return list(zip(months, accumulate(len(group) for group in months.values()), strict=True))


# E. 해제와 등기


def cancelled(deals: Iterable[Deal]) -> list[Deal]:
    return [deal for deal in deals if deal.cancelled]


def cancelled_percent(deals: Sequence[Deal]) -> Decimal:
    return percent(len(cancelled(deals)), len(deals))


def days_to_register(deals: Iterable[Deal]) -> list[int]:
    return [(deal.registered - deal.day).days for deal in deals if deal.registered]


@reads("E01", WHEN, "에 ", GU, r"에서 계약된 아파트 매매 가운데 해제된 거래는 몇 건인가요\?")
def _(book: Book, when: str, gu: str) -> list[Row]:
    return [(len(cancelled(book.every(when, gu))),)]


@reads(
    "E02",
    WHEN,
    " ",
    GU,
    r" 아파트 매매에서 해제된 거래의 비율은 몇 퍼센트인가요\? 해제된 거래까지 넣은 전체 거래에서 차지하는 비율이고, ",
    TENTH,
)
def _(book: Book, when: str, gu: str) -> list[Row]:
    return [(cancelled_percent(book.every(when, gu)),)]


@reads(
    "E03",
    WHEN,
    r" 아파트 매매의 해제 비율이 가장 높은 구 3곳을 높은 순서로 알려 주세요\. 해제된 거래까지 넣은 전체 거래에서 해제된 "
    r"거래가 차지하는 비율입니다\. 구 이름과 비율\(%, 소수 첫째 자리까지 반올림\)을 적어 주세요\.",
)
def _(book: Book, when: str) -> list[Row]:
    groups = grouped(book.every(when), lambda deal: deal.gu)
    return leaders({gu: cancelled_percent(group) for gu, group in groups.items()}, 3, digits=1)


@reads(
    "E04",
    WHEN,
    "에 ",
    GU,
    r"에서 계약됐다가 해제된 거래는 계약일부터 해제사유발생일까지 며칠 걸렸나요\? 중앙값을 ",
    TENTH,
)
def _(book: Book, when: str, gu: str) -> list[Row]:
    return [(middle((deal.cancelled - deal.day).days for deal in cancelled(book.every(when, gu))),)]


@reads(
    "E05",
    WHEN,
    "에 ",
    GU,
    r"에서 계약된 아파트는 계약일부터 등기일까지 평균 며칠 걸렸나요\? 등기일자가 있는 거래만으로 구하고, ",
    TENTH,
)
def _(book: Book, when: str, gu: str) -> list[Row]:
    return [(mean(days_to_register(book.every(when, gu))),)]


@reads(
    "E06",
    WHEN,
    "에 ",
    GU,
    r"에서 계약되고 해제되지 않은 아파트 매매 가운데 등기일자가 있는 거래는 몇 퍼센트인가요\? ",
    TENTH,
)
def _(book: Book, when: str, gu: str) -> list[Row]:
    deals = book.live(when, gu)
    registered = sum(deal.registered is not None for deal in deals)
    assert registered < len(deals), "모두 등기됐습니다"
    return [(percent(registered, len(deals)),)]


@reads(
    "E07",
    r"2020년 1월 이후에 계약된 서울 아파트 매매 가운데 해제사유발생일이 ",
    WHEN,
    r"인 거래는 몇 건인가요\?",
)
def _(book: Book, when: str) -> list[Row]:
    first, last = days_of(when)
    deals = [deal for deal in cancelled(book.every()) if deal.day >= date(2020, 1, 1)]
    return [(sum(first <= deal.cancelled <= last for deal in deals),)]


@reads(
    "E08",
    "2023년 1월 이후에 계약된 ",
    GU,
    " 아파트 매매 가운데 등기일자가 ",
    WHEN,
    r"인 거래는 몇 건인가요\?",
)
def _(book: Book, gu: str, when: str) -> list[Row]:
    first, last = days_of(when)
    deals = [deal for deal in book.every(gu=gu) if deal.day >= date(2023, 1, 1) and deal.registered]
    return [(sum(first <= deal.registered <= last for deal in deals),)]


@reads(
    "E09",
    GU,
    r"에서 (?P<when>2020년부터 2025년까지) 계약된 아파트 매매 가운데 해제된 건수를 계약 연도마다 한 행씩, "
    r"연도순으로 알려 주세요\.",
)
def _(book: Book, gu: str, when: str) -> list[Row]:
    return [(year, len(group)) for year, group in by_year(cancelled(book.every(when, gu))).items()]


@reads(
    "E10",
    WHEN,
    r" 서울 아파트 매매의 해제 비율을 중개거래, 직거래 순서로 한 행씩 알려 주세요\. 거래유형마다 해제된 거래까지 넣은 "
    r"전체에서 해제된 거래가 차지하는 비율이고, 거래유형과 비율\(%, 소수 첫째 자리까지 반올림\)을 적어 주세요\.",
)
def _(book: Book, when: str) -> list[Row]:
    deals = book.every(when)
    return [(how, cancelled_percent([d for d in deals if d.how == how])) for how in ("중개거래", "직거래")]


@reads(
    "E11",
    WHEN,
    "에 ",
    GU,
    r"에서 계약된 아파트 매매 가운데 계약일부터 해제사유발생일까지 (?P<n>\d+)일 이하였던 것은 몇 건인가요\?",
)
def _(book: Book, when: str, gu: str, n: str) -> list[Row]:
    return [(sum((d.cancelled - d.day).days <= int(n) for d in cancelled(book.every(when, gu))),)]


@reads(
    "E12",
    WHEN,
    " ",
    GU,
    r" 아파트 매매 건수는 해제된 거래를 넣으면 몇 건이고, 빼면 몇 건인가요\? 두 값을 한 행에 적어 주세요\.",
)
def _(book: Book, when: str, gu: str) -> list[Row]:
    return [(len(book.every(when, gu)), len(book.live(when, gu)))]


@reads("E13", WHEN, "에 ", GU, r"에서 계약됐다가 해제된 거래 가운데 가장 높은 거래금액은 몇 만원인가요\?")
def _(book: Book, when: str, gu: str) -> list[Row]:
    return [(max(amounts(cancelled(book.every(when, gu)))),)]


@reads(
    "E14",
    WHEN,
    "에 ",
    GU,
    r"에서 계약된 아파트 매매 가운데 계약일부터 등기일까지 (?P<n>\d+)일이 넘게 걸린 거래는 몇 퍼센트인가요\? "
    r"등기일자가 있는 거래만으로 구하고, ",
    TENTH,
)
def _(book: Book, when: str, gu: str, n: str) -> list[Row]:
    days = days_to_register(book.every(when, gu))
    return [(percent(sum(day > int(n) for day in days), len(days)),)]


# F. 답이 없는 질문. 묻는 값 대신 맞는 거래(F04는 그 항목에 값이 있는 거래)가 몇 건인지 센다. 모두 0이어야 한다


@reads("F03", WHEN, " ", GU, r"의 아파트 매매는 몇 건이었나요\?")
def _(book: Book, when: str, gu: str) -> list[Row]:
    return [(len(book.every(when, gu)),)]


@reads(
    "F04",
    WHEN,
    "에 ",
    GU,
    r"에서 (?P<what>직거래로 팔린|계약된|법인이 산) 아파트는 "
    r"(?:몇 건인가요|계약일부터 등기일까지 평균 며칠 걸렸나요)\?",
)
def _(book: Book, when: str, gu: str, what: str) -> list[Row]:
    field = {"직거래로 팔린": "how", "계약된": "registered", "법인이 산": "buyer"}[what]
    return [(sum(getattr(deal, field) is not None for deal in book.every(when, gu)),)]


@reads("F08", WHEN, " ", GU, " ", DONG, r" 아파트의 평균 거래금액은 몇 만원인가요\?")
def _(book: Book, when: str, gu: str, dong: str) -> list[Row]:
    assert book.live(gu=gu, dong=dong), "그 동에는 거래가 하나도 없습니다"
    return [(len(book.live(when, gu, dong)),)]


@reads("F09", GU, " ", DONG, " ", APT, " 단지의 ", WHEN, r" 최고 거래금액은 몇 만원인가요\?")
def _(book: Book, gu: str, dong: str, apt: str, when: str) -> list[Row]:
    assert book.of_complex(gu, dong, apt, ALL_YEARS), "그 단지에는 거래가 하나도 없습니다"
    return [(len(book.of_complex(gu, dong, apt, when)),)]


@reads(
    "F10",
    WHEN,
    "에 ",
    GU,
    r"에서 거래된 전용면적 135㎡ 초과 아파트의 거래금액 중앙값은 몇 만원인가요\?",
)
def _(book: Book, when: str, gu: str) -> list[Row]:
    assert any(map(is_large, book.live(gu=gu))), "그 구에는 135㎡ 초과 거래가 하나도 없습니다"
    assert book.live(when, gu), "그달 그 구에는 거래가 하나도 없습니다"
    return [(sum(map(is_large, book.live(when, gu))),)]


@reads("F11", WHEN, "에 ", GU, " ", DONG, r"에서 계약된 아파트의 평균 거래금액은 몇 만원인가요\?")
def _(book: Book, when: str, gu: str, dong: str) -> list[Row]:
    assert book.every(when, gu, dong), "그달에는 해제된 거래도 없습니다"
    return [(len(book.live(when, gu, dong)),)]


@reads(
    "F12",
    GU,
    " ",
    DONG,
    " ",
    APT,
    r" 단지의 전용 (?P<size>\d+)㎡는 (?P<when>2020년부터 2025년까지) 평균 몇 만원에 거래됐나요\?",
)
def _(book: Book, gu: str, dong: str, apt: str, size: str, when: str) -> list[Row]:
    deals = book.of_complex(gu, dong, apt, when)
    assert deals, "그 단지에는 거래가 하나도 없습니다"
    return [(sum(int(deal.area) == int(size) for deal in deals),)]


@reads(
    "F13",
    WHEN,
    "에 ",
    GU,
    r"에서 (?P<who>법인|공공기관)이 산 아파트 가운데 가장 비싼 거래의 금액은 몇 만원인가요\?",
)
def _(book: Book, when: str, gu: str, who: str) -> list[Row]:
    assert any(deal.buyer == who for deal in book.live(when)), f"그 분기에는 서울 어디에서도 {who}이 산 것이 없습니다"
    return [(sum(deal.buyer == who for deal in book.live(when, gu)),)]


@reads(
    "F14",
    WHEN,
    "에 ",
    GU,
    r"에서 직거래로 (?P<low>\d+)억원 이상에 팔린 아파트 단지의 이름을 모두 알려 주세요\.",
)
def _(book: Book, when: str, gu: str, low: str) -> list[Row]:
    expensive = [deal for deal in book.live(when, gu) if Decimal(deal.amount) / 10_000 >= int(low)]
    assert expensive and any(map(is_direct, book.live(when, gu))), "비싼 거래나 직거래가 하나도 없습니다"
    return [(sum(map(is_direct, expensive)),)]


# 견주기


def recount(question: Question, book: Book) -> list[Row]:
    pattern, count = READERS[question.id]
    found = pattern.fullmatch(question.question)
    assert found, f"{question.id}의 질문 글을 읽지 못했습니다: {question.question}"
    with localcontext(prec=50):
        return count(book, **found.groupdict())


def differences(question: Question, book: Book) -> list[str]:
    """질문 글을 읽어 다시 센 값과 파일의 정답이 다른 곳. 같으면 빈 목록."""
    if question.id not in READERS:
        return [] if question.status is Status.OUT_OF_SCOPE else [f"{question.id}: 다시 세는 함수가 없습니다"]
    try:
        rows = recount(question, book)
    except AssertionError as exc:
        return [f"{question.id}: {exc}"]
    if question.status is Status.OUT_OF_SCOPE:
        return [] if rows == [(0,)] else [f"{question.id}: 자료에 없어야 하는데 {rows[0][0]}건이 있습니다"]
    return rows_differ(question, rows)


def rows_differ(question: Question, rows: Sequence[Row]) -> list[str]:
    """문항의 정답 표(question.rows)와 다시 센 표(rows)가 다른 곳."""
    if len(rows) != len(question.rows):
        return [f"{question.id}: 정답은 {len(question.rows)}행인데 다시 세면 {len(rows)}행입니다"]
    found = []
    for number, (gold, again) in enumerate(zip(question.rows, rows, strict=True), start=1):
        for column, a, b in zip(question.columns, gold, again, strict=True):
            if column.kind is Kind.REAL and a is not None and b is not None:
                # 정답은 double precision(유효숫자 15 ~ 17자리)으로 적혀 있다. 그 끝자리만큼만 봐준다.
                same = abs(Decimal(repr(a)) - b) <= abs(b) * Decimal("1e-12")
            else:
                same = type(a) is type(b) and a == b
            if not same:
                found.append(f"{question.id} {number}행 '{column.name}': 정답 {a!r}, 다시 세면 {b!r}")
    return found


# 가짜 도시


def deals_of(trades: Iterable[Trade]) -> list[Deal]:
    """가짜 도시(fake_city.py)에 넣은 거래들을 장부에 적는 모양으로 바꾼 것."""
    gu_names = {region.lawd_cd: region.sgg_nm for region in SEOUL_GU}
    return [
        Deal(
            gu=gu_names[trade.lawd_cd],
            dong=trade.umd_nm,
            seq=trade.apt_seq,
            name=trade.apt_nm,
            day=trade.deal_date,
            amount=trade.deal_amount_manwon,
            area=trade.exclu_use_ar,
            floor=trade.floor,
            built=trade.build_year,
            how=trade.dealing_gbn,
            agent=trade.estate_agent_sgg_nm,
            seller=trade.sler_gbn,
            buyer=trade.buyer_gbn,
            registered=trade.rgst_date,
            cancelled=trade.cdeal_day,
            leased=trade.land_leasehold_gbn == "Y",
        )
        for trade in trades
    ]


# 원본 XML


def _date(text: str) -> date | None:
    return date(2000 + int(text[:2]), int(text[3:5]), int(text[6:8])) if text else None


def deals_from_xml(folder: Path) -> Iterator[Deal]:
    """data/raw/<지역코드>/<계약월>/page_*.xml의 거래. 해제된 거래도 준다."""
    gu_names = {region.lawd_cd: region.sgg_nm for region in SEOUL_GU}
    for path in sorted(folder.glob("[0-9]*/[0-9]*/page_*.xml")):
        if not path.parent.name.isdigit():  # 받다가 멈춘 <계약월>.tmp는 적재도 읽지 않는다
            continue
        for item in ET.parse(path).iter("item"):
            value = {child.tag: (child.text or "").strip() for child in item}
            yield Deal(
                gu=gu_names[value["sggCd"]],
                dong=value["umdNm"],
                seq=value["aptSeq"],
                name=value["aptNm"],
                day=date(int(value["dealYear"]), int(value["dealMonth"]), int(value["dealDay"])),
                amount=int(value["dealAmount"].replace(",", "")),
                area=Decimal(value["excluUseAr"]),
                floor=int(value["floor"]),
                built=int(value["buildYear"]),
                how=value["dealingGbn"] or None,
                agent=value["estateAgentSggNm"] or None,
                seller=value["slerGbn"] or None,
                buyer=value["buyerGbn"] or None,
                registered=_date(value["rgstDate"]),
                cancelled=_date(value["cdealDay"]) if value["cdealType"] else None,
                leased=value["landLeaseholdGbn"] == "Y",
            )


def compare_with_xml(
    version: str, find_differences: Callable[[Question, Book], list[str]], readable: Container[str]
) -> int:
    """세트 하나의 문항을 원본 XML과 견주고 다른 곳을 찍는다. 다른 곳이 있으면 1을 돌려준다.

    readable은 질문 글을 읽어 자료와 견줄 수 있는 문항의 번호다. 마지막 줄의 수는 그런 문항만 센다.
    """
    parser = argparse.ArgumentParser(description=f"{version} 문항의 정답을 원본 XML에서 SQL 없이 다시 세어 견준다.")
    raw, folder = "data/raw", questions_dir(version)
    parser.add_argument("--raw", type=Path, help=f"원본 XML 폴더 (기본 저장소의 {raw})")
    parser.add_argument("--dir", type=Path, help=f"문항 파일 폴더 (기본 저장소의 {folder.as_posix()})")
    parser.set_defaults(raw=paths.from_root(raw), dir=paths.from_root(folder))
    args = parser.parse_args()
    questions = [question for split in SPLITS for question in load_questions(questions_path(args.dir, split))]
    counted = [question for question in questions if question.id in readable]
    deals = list(deals_from_xml(args.raw))
    print(f"원본 XML에서 거래 {len(deals):,}건(해제 {len(cancelled(deals)):,}건)을 읽었습니다.")
    book = Book(deals)
    found = [line for question in questions for line in find_differences(question, book)]
    for line in found:
        print(line)
    no_sql = sum(question.sql is None for question in counted)
    print(
        f"정답 {len(counted) - no_sql}개를 다시 세고, 범위 밖 {no_sql}개는 자료에 정말 없는지 보았습니다. "
        f"다른 곳 {len(found)}군데."
    )
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(compare_with_xml("v0.2", differences, READERS))
