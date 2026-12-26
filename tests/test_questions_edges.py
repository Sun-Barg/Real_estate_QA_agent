"""조건의 경계에 걸리는 거래로만 만든 가짜 도시(fake_city.make_edges)에서 틀의 SQL이 질문과 같은 뜻인지 본다.

test_questions_city.py는 문항을 만드는 길을 그대로 따라가 틀마다 문항 하나를 본다. '60㎡ 이하'를 '60㎡ 미만'으로 잘못
적었어도 뽑힌 구와 해에 딱 60㎡인 거래가 없으면 답이 같다. 여기서는 버리는 규칙을 걸기 전의 초안을 틀마다 여러 개
뽑아, 정답 SQL과 버리는 규칙에 쓰는 SQL(base, needs)의 값을 recount.py처럼 SQL 없이 센 값과 견준다.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, replace
from datetime import date
from decimal import InvalidOperation
from statistics import StatisticsError

import pytest
import recount as recount_module
from conftest import temporary_agent, temporary_schema
from fake_city import load_city, make_edges
from fakes import items_for, unit_with
from recount import (
    ALL_YEARS,
    READERS,
    Book,
    Row,
    by_month,
    cancelled,
    counts,
    deals_of,
    is_direct,
    is_large,
    month_of,
    recount,
    rows_differ,
)

from real_estate_qa_agent.cache import UnitKey
from real_estate_qa_agent.questions.draft import Draft
from real_estate_qa_agent.questions.draw import Draw, Pool, Rejected
from real_estate_qa_agent.questions.spec import Column, Question
from real_estate_qa_agent.questions.templates import templates_of
from real_estate_qa_agent.regions import SEOUL_GU
from real_estate_qa_agent.sqltool import SqlTool

# 이 파일은 v0.2 세트(틀 84개)를 본다.
TEMPLATES = templates_of("v0.2")
WITH_SQL = [template_id for template_id in sorted(TEMPLATES) if not "F01" <= template_id <= "F07"]
DRAFTS = 12  # 틀마다 견주는 초안의 수


@dataclass(frozen=True)
class Edges:
    book: Book
    pool: Pool
    tool: SqlTool

    def drafts(self, template_id: str) -> Iterator[Draft]:
        for attempt in range(1_000):
            try:
                yield TEMPLATES[template_id].fill(Draw(self.pool, "경계", template_id, attempt))
            except Rejected:
                continue

    def ask(self, template_id: str, draft: Draft) -> Question:
        """버리는 규칙을 걸지 않고 정답 SQL의 결과를 붙인다."""
        result = self.tool.run(draft.sql)
        assert result.error is None and not result.truncated, result.error
        columns = tuple(Column(name, *rule) for name, rule in zip(result.columns, draft.columns, strict=True))
        return Question(
            template_id, "", "", draft.question, draft.status, draft.sql, columns, result.rows, draft.rules, (), None
        )


@pytest.fixture(scope="module")
def edges() -> Iterator[Edges]:
    with temporary_schema() as owner, temporary_agent(owner) as agent_db:
        trades = make_edges()
        load_city(owner, trades)
        yield Edges(Book(deals_of(trades)), Pool(agent_db.agent), SqlTool(agent_db.agent))


def counted_from(question: Question, book: Book, said: dict[str, str]) -> tuple[list[Row], int]:
    """다시 센 답과, 그 답의 평균·중앙값·비율 가운데 가장 적은 거래에서 나온 것의 거래 수."""
    sizes = []

    def noting(name: str, size: object) -> object:
        original = getattr(recount_module, name)

        def wrapped(*args: object) -> object:
            args = (args[0], args[1]) if name == "percent" else (list(args[0]),)
            sizes.append(size(*args))
            return original(*args)

        return wrapped

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(recount_module, "mean", noting("mean", len))
        patch.setattr(recount_module, "middle", noting("middle", len))
        patch.setattr(recount_module, "percent", noting("percent", lambda part, whole: whole))
        try:
            rows = recount(question, book)
        except (InvalidOperation, StatisticsError, ValueError):
            rows = [(None,) * len(question.columns)]  # 고른 거래가 없으면 SQL의 평균과 최고가는 빈 값이다
    if question.id in ("A09", "C09", "D09"):  # 합계와 월평균, 그리고 구 전체를 바탕으로 보는 동의 순위
        sizes = [len(book.live(said["when"], said.get("gu")))]
    return rows, min(sizes, default=0)


def needed(template_id: str, book: Book, said: dict[str, str]) -> list[int]:
    """문항이 되려면 0이 아니어야 하는 수(needs)를 SQL 없이 센 값. 예, 아니요로 묻는 것은 1과 0이다."""
    when, gu, dong = (said.get(name) for name in ("when", "gu", "dong"))

    def apt() -> int:
        seq = book.complex(gu, dong, said["apt"])
        return sum(deal.seq == seq for deal in book.live(gu=gu))

    match template_id:
        case "B14":
            deals = book.live(when, gu)
            return [sum(map(is_direct, deals)), sum(map(is_large, deals))]
        case "C06":
            both = ([d for d in book.live(when, said[name]) if int(d.area) == 84] for name in ("one", "other"))
            return [int(all(both))]
        case "C08":
            n = counts(book.live(when), lambda deal: deal.gu)
            return [int(list(n.values()).count(n[gu]) == 1)]
        case "C09":
            n = counts(book.live(when, gu), lambda deal: deal.dong)
            return [int(sum(size >= 30 for size in n.values()) >= 2)]
        case "C11":
            before, after = (
                counts(book.live(f"{int(said['year']) - back}년"), lambda deal: deal.gu) for back in (1, 0)
            )
            return [sum(after[name] > n for name, n in before.items())]
        case "D10":
            return [sum(len(group) <= int(said["n"]) for group in by_month(book.live(ALL_YEARS, gu)).values())]
        case "D12":
            before, after = (len(book.live(f"{int(said['year']) - back}년 {said['month']}월", gu)) for back in (1, 0))
            return [after - before]
        case "D13":
            n = counts(book.live(gu=gu), month_of)
            return [int(all(n[month] >= int(said["n"]) for month in ("202001", "202002", "202003")))]
        case "E06":
            return [sum(deal.registered is None for deal in book.live(when, gu))]
        case "F08":
            return [len(book.live(gu=gu, dong=dong)), len(book.live(when, gu))]
        case "F09" | "F12":
            return [apt()]
        case "F10":
            return [sum(map(is_large, book.live(gu=gu))), len(book.live(when, gu))]
        case "F11":
            return [len(book.every(when, gu, dong))]
        case "F13":
            return [len(book.live(when, gu)), sum(deal.buyer == said["who"] for deal in book.live(when))]
        case "F14":
            deals = book.live(when, gu)
            return [sum(map(is_direct, deals)), sum(deal.amount >= int(said["low"]) * 10_000 for deal in deals)]
    return []


def agrees(edges: Edges, template_id: str, draft: Draft) -> bool:
    """초안의 SQL이 모두 다시 센 값과 같은지 본다. 동률이나 0건처럼 물을 수 없는 값이면 False다.

    그런 값을 버리는지는 test_questions_city.py가 본다.
    """
    said = READERS[template_id][0].fullmatch(draft.question).groupdict()
    assert [edges.pool.number(query) for _, query in draft.needs] == needed(template_id, edges.book, said)
    question = edges.ask(template_id, draft)
    try:
        rows, base = counted_from(question, edges.book, said)
    except AssertionError:
        return False
    assert rows_differ(question, rows) == []
    assert draft.base is None or edges.pool.number(draft.base) == base
    return True


@pytest.mark.parametrize("template_id", WITH_SQL)
def test_sql_means_what_the_question_says(edges: Edges, template_id: str) -> None:
    compared = 0
    for draft in edges.drafts(template_id):
        compared += agrees(edges, template_id, draft)
        if compared == DRAFTS:
            return
    raise AssertionError(f"견줄 수 있는 초안이 {compared}개뿐입니다")


class At(Draw):
    """난수 대신 정한 구와 때를 내놓는다. 경계에 걸린 곳을 찾아서 물을 때 쓴다."""

    def __init__(self, pool: Pool, gu: str, year: int, month: int = 1) -> None:
        super().__init__(pool, "", "", 0)
        self._gu, self._year, self._month = gu, year, month

    def gu(self) -> str:
        return self._gu

    def year_number(self, first: int = 0, last: int = 0) -> int:
        return self._year

    def month_number(self, first: tuple[int, int] = (0, 0)) -> tuple[int, int]:
        return self._year, self._month


def test_ranking_starts_at_thirty_deals(edges: Edges) -> None:
    # C09의 '30건 이상'이 틀렸는지는 딱 29건이나 30건인 동이 있거나 30건 이상인 동이 하나뿐인 곳에서만 드러난다.
    places = []
    for region in SEOUL_GU:
        for number in range(2020, 2026):
            sizes = counts(edges.book.live(f"{number}년", region.sgg_nm), lambda deal: deal.dong).values()
            if {29, 30} & set(sizes) or sum(size >= 30 for size in sizes) < 2:
                places.append(At(edges.pool, region.sgg_nm, number))
    asked = [agrees(edges, "C09", TEMPLATES["C09"].fill(place)) for place in places]
    assert asked.count(True) >= 15 and asked.count(False) >= 15  # 순위를 물을 수 있는 곳과 없는 곳이 모두 있다


def test_the_first_day_of_the_asked_contracts_counts() -> None:
    # E07은 2020년 1월, E08은 2023년 1월 이후의 계약만 센다. 바로 그 첫날에 계약해 반년 뒤에 해제되거나 등기된 거래는
    # 위의 도시에 없어서 따로 넣어 본다.
    key = UnitKey("11110", "202001")
    _, (deal,) = unit_with(key, items_for(key, 1))
    trades = [
        replace(deal, deal_date=date(2020, 1, 1), cdeal_type="O", cdeal_day=date(2020, 7, 31)),
        replace(deal, deal_date=date(2020, 1, 2), cdeal_type="O", cdeal_day=date(2020, 7, 1)),
        replace(deal, deal_ym="202212", deal_date=date(2022, 12, 31), rgst_date=date(2023, 7, 1)),
        replace(deal, deal_ym="202301", deal_date=date(2023, 1, 1), rgst_date=date(2023, 7, 31)),
        replace(deal, deal_ym="202301", deal_date=date(2023, 1, 2), rgst_date=date(2023, 7, 1)),
    ]
    with temporary_schema() as owner, temporary_agent(owner) as agent_db:
        load_city(owner, trades)
        few = Edges(Book(deals_of(trades)), Pool(agent_db.agent), SqlTool(agent_db.agent))
        for template_id, year in (("E07", 2020), ("E08", 2023)):
            draft = TEMPLATES[template_id].fill(At(few.pool, "종로구", year, 7))
            assert agrees(few, template_id, draft)
            assert few.ask(template_id, draft).rows == ((2,),)


def test_only_cancelled_deals_are_cancelled(edges: Edges) -> None:
    # 도시에 해제된 거래와 아닌 거래가 함께 있어야 위의 시험이 둘을 가른다.
    deals = edges.book.every()
    assert 0.1 < len(cancelled(deals)) / len(deals) < 0.4
