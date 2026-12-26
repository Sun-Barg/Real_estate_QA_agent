"""가짜 도시(fake_city.py)를 임시 스키마에 넣고 문항을 만들어 본다.

정답 SQL이 질문과 같은 뜻인지는 recount.py가 질문 글만 읽고 SQL 없이 다시 센 값과 견주어 본다. 버리는 규칙, 확인
명령, 검수 파일도 여기서 본다. 도시를 만들고 넣는 데 몇 초가 걸려 이 파일의 시험들이 함께 쓴다.
"""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from collections.abc import Callable, Iterator, Sequence
from contextlib import suppress
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from functools import cached_property
from itertools import product
from pathlib import Path
from statistics import StatisticsError

import pytest
import recount as recount_module
from conftest import AgentDb, temporary_agent, temporary_schema, use_agent_env
from fake_city import load_city, make_city
from recount import READERS, Book, Deal, Row, days_of, deals_of, differences, mean, month_of, recount, rows_differ

from real_estate_qa_agent.answer import STATUS_LABELS, Status
from real_estate_qa_agent.errors import QuestionSetError
from real_estate_qa_agent.parse import Trade
from real_estate_qa_agent.questions import build, questions_path, record_path
from real_estate_qa_agent.questions.__main__ import main
from real_estate_qa_agent.questions.build import Drawn, dev_ids, draw_question, settle
from real_estate_qa_agent.questions.check import set_problems
from real_estate_qa_agent.questions.draft import (
    FIND_APT,
    INT,
    LIVE_ONLY,
    PYEONG,
    RULE_MEANINGS,
    TEXT,
    WHOLE_AREA,
    ZERO_IS_ANSWER,
    Draft,
    Template,
    real,
)
from real_estate_qa_agent.questions.draw import FULL_YEARS, Draw, Period, Pool, Rejected, squeeze, year
from real_estate_qa_agent.questions.spec import Kind, Question, dump_questions, load_questions
from real_estate_qa_agent.questions.templates import templates_of
from real_estate_qa_agent.regions import SEOUL_GU
from real_estate_qa_agent.sqltool import SqlTool

# 이 파일은 v0.2 세트(틀 84개)를 본다.
TEMPLATES = templates_of("v0.2")
SEED = "가짜 도시"


@dataclass(frozen=True)
class City:
    trades: list[Trade]
    deals: list[Deal]
    book: Book
    db: AgentDb
    pool: Pool
    tool: SqlTool
    drawn: list[Drawn]

    @property
    def questions(self) -> list[Question]:
        return [item.question for item in self.drawn]

    @cached_property
    def nothing_cancelled(self) -> Book:
        """해제된 거래도 이루어진 거래로 보는 장부."""
        return with_every(self, cancelled=lambda deal: None)


@pytest.fixture(scope="module")
def city() -> Iterator[City]:
    with temporary_schema() as owner, temporary_agent(owner) as agent_db:
        trades = make_city()
        load_city(owner, trades)
        deals = deals_of(trades)
        pool, tool = Pool(agent_db.agent), SqlTool(agent_db.agent)
        drawn = [draw_question(TEMPLATES[template_id], SEED, pool, tool) for template_id in sorted(TEMPLATES)]
        yield City(trades, deals, Book(deals), agent_db, pool, tool, drawn)


def problems_of(questions: Sequence[Question], book: Book) -> list[str]:
    return [line for question in questions for line in differences(question, book)]


# 정답


def test_answers_match_a_recount_without_sql(city: City) -> None:
    assert [question.id for question in city.questions] == sorted(TEMPLATES)
    assert problems_of(city.questions, city.book) == []


def test_recount_notices_a_wrong_answer(city: City) -> None:
    # 위의 시험이 언제나 통과하는 것이 아닌지 본다. 정답의 숫자 하나를 1만큼 바꾼다.
    for question in city.questions:
        if question.sql is None:
            continue
        *head, last = question.rows
        index = next(i for i, column in enumerate(question.columns) if column.kind in (Kind.INT, Kind.REAL, Kind.TEXT))
        value = last[index]
        changed = f"{value}x" if isinstance(value, str) else value + 1
        wrong = replace(question, rows=(*head, (*last[:index], changed, *last[index + 1 :])))
        assert len(problems_of([wrong], city.book)) == 1, question.id


def test_answers_do_not_depend_on_the_order_of_loading(city: City) -> None:
    # 정답은 클라우드의 DB에서 만들고 유료 실행은 PC의 DB에서 한다. 행이 든 순서가 달라도 같아야 한다.
    with temporary_schema() as owner, temporary_agent(owner) as other:
        load_city(owner, reversed(city.trades))
        assert set_problems(SqlTool(other.agent), city.questions) == []
        # 값을 고를 목록이 순서까지 같으면 같은 seed에서 같은 값이 뽑힌다.
        pool = Pool(other.agent)
        assert len(city.pool._seen) > 100
        for query, rows in city.pool._seen.items():
            assert pool.rows(query) == rows, query


# 틀


NO_TRAP = {"A06", "A11", "A14", "B14", "C08", "D06", "E05", *(f"F{n:02d}" for n in range(1, 15) if n != 11)}


def test_traps_and_rules_of_the_templates(city: City) -> None:
    traps = {question.id: len(question.traps) for question in city.questions}
    assert {template_id for template_id, n in traps.items() if n == 0} == NO_TRAP
    assert sum(traps.values()) == 76
    for question in city.questions:
        sql = " ".join([question.sql or "", *(trap.sql for trap in question.traps)])
        assert "trade_id" not in sql, question.id
        assert len({trap.mistake for trap in question.traps}) == len(question.traps)
        # 해제를 묻지 않는 문항은 뷰로 답하고, 그 규칙에 기댄다고 적는다.
        assert (LIVE_ONLY in question.rules) == ("apt_trade_not_cancelled" in (question.sql or "")) or question.id in (
            "E05",
            "E06",
            "E08",
            "E14",
        ), question.id


def with_every(city: City, **changes: Callable[[Deal], object]) -> Book:
    """거래마다 항목을 바꾼 장부. 실수 하나를 거래 쪽에서 흉내 낸다."""
    return Book(deal._replace(**{name: change(deal) for name, change in changes.items()}) for deal in city.deals)


def wrong_answer(city: City, question: Question, mistake: str) -> list[Row]:
    """함정이 말하는 실수를 Python으로 저질러 낸 답."""
    said = READERS[question.id][0].fullmatch(question.question)
    assert said is not None
    book, when, gu = city.book, said.groupdict().get("when"), said.groupdict().get("gu")

    def again(changed: Book) -> list[Row]:
        try:
            return recount(question, changed)
        except (InvalidOperation, StatisticsError):
            return [(None,)]  # 고른 거래가 하나도 없으면 SQL의 평균과 중앙값은 빈 값이다

    def last_column(change: Callable[[Decimal], Decimal]) -> list[Row]:
        return [(*row[:-1], change(row[-1])) for row in again(book)]

    def every_deal_alone() -> list[Row]:
        deals = sorted(book.live(when, gu), key=lambda deal: (-deal.amount, deal.name, deal.day))
        return [(deal.name, deal.amount) for deal in deals[:3]]

    def top_by(value: Callable[[list[Deal], list[Deal]], object], n: int) -> list[str]:
        """구를 value(그해의 거래, 전년의 거래)가 큰 순서로 n개."""
        year = int(said["year"] if "year" in said.groupdict() else when[:4])
        gus = [region.sgg_nm for region in SEOUL_GU]
        return sorted(gus, key=lambda g: value(book.live(f"{year}년", g), book.live(f"{year - 1}년", g)))[: -n - 1 : -1]

    def direct(deals: list[Deal]) -> int:
        return sum(deal.how == "직거래" for deal in deals)

    match question.id, mistake:
        case _, "해제된 거래를 넣음" | "두 칸에 모두 해제를 넣은 건수를 적음":
            return again(city.nothing_cancelled)
        case _, text if text.startswith("전용면적이 꼭"):
            return again(with_every(city, area=lambda deal: deal.area if deal.area % 1 == 0 else Decimal("0.5")))
        case _, "전용면적을 반올림해서 고름":
            return again(with_every(city, area=lambda deal: deal.area.quantize(Decimal(1), ROUND_HALF_UP)))
        case "A04" | "E04", "중앙값 대신 평균을 냄":
            with pytest.MonkeyPatch.context() as patch:
                patch.setattr(recount_module, "middle", recount_module.mean)
                return again(book)
        case "A12", "금액 합을 면적 합으로 나눔":
            deals = book.live(when, gu)
            return [(Decimal(sum(deal.amount for deal in deals)) / sum(deal.area for deal in deals),)]
        case "A13", "단지 번호가 아니라 단지명으로 셈":
            return again(with_every(city, seq=lambda deal: deal.name))
        case "B02", _:  # 10층 이상을 10층 초과로 읽는 것은 모든 층을 하나씩 낮춘 것과 같다
            assert mistake == f"{said['floor']}층을 빠뜨림"
            return again(with_every(city, floor=lambda deal: deal.floor - 1))
        case "B04", _:
            assert mistake == f"{said['built']}년에 지은 것을 빠뜨림"
            return again(with_every(city, built=lambda deal: deal.built - 1))
        case "B06", "매수자와 매도자를 바꿈":
            return again(with_every(city, buyer=lambda deal: deal.seller, seller=lambda deal: deal.buyer))
        case "B07", _:
            assert mistake == f"{said['high']}억원인 거래를 넣음"
            limit = int(said["high"]) * 10_000
            return again(with_every(city, amount=lambda deal: deal.amount - (deal.amount == limit)))
        case "B10", "층 조건을 빠뜨림":
            return again(with_every(city, floor=lambda deal: 99))
        case "B13", "소재지가 두 곳 이상인 거래를 빠뜨림":
            return again(with_every(city, agent=lambda d: d.agent if d.agent and d.agent.count("서울") == 1 else None))
        case "C07", "단지로 묶지 않고 비싼 거래를 늘어놓음":
            return every_deal_alone()
        case "C09", "30건 조건을 빠뜨림":
            unit = defaultdict(list)
            for deal in book.live(when, gu):
                unit[deal.dong].append(deal.amount / deal.area)
            return [max(((dong, sum(prices) / len(prices)) for dong, prices in unit.items()), key=lambda row: row[1])]
        case "C10", "비율이 아니라 건수로 줄 세움":
            found = [(g, book.live(when, g)) for g in top_by(lambda now, _: direct(now), 3)]
            return [(g, Decimal(100 * direct(deals)) / len(deals)) for g, deals in found]
        case "C11", "비율이 아니라 늘어난 건수로 줄 세움":
            (g,) = top_by(lambda now, before: len(now) - len(before), 1)
            now, before = (len(book.live(f"{int(said['year']) - back}년", g)) for back in (0, 1))
            return [(g, Decimal(100 * (now - before)) / before)]
        case "C12", "서울 전체 거래의 평균이 아니라 구 평균들의 평균과 견줌":
            means = [mean(deal.amount for deal in book.live(when, region.sgg_nm)) for region in SEOUL_GU]
            return [(sum(value > mean(means) for value in means),)]
        case "D05", "전년이 아니라 올해 건수로 나눔":
            return last_column(lambda percent: 100 * percent / (100 + percent))
        case "D11", "상반기가 아니라 하반기 값으로 나눔":
            return last_column(lambda percent: 100 * percent / (100 + percent))
        case "D13", "처음 떨어진 달이 아니라 건수가 가장 적은 달을 답함":
            n = Counter(month_of(deal) for deal in book.live(gu=gu))
            return [(min(sorted(n), key=lambda month: n[month]),)]
        case "E01" | "E09", "계약일이 아니라 해제사유발생일로 해를 고름":
            return again(with_every(city, day=lambda deal: deal.cancelled or deal.day))
        case "E02" | "E03" | "E10", "분모에서 해제된 거래를 뺌":
            return last_column(lambda percent: 100 * percent / (100 - percent))
        case "E07", "해제사유발생일이 아니라 계약일로 달을 고름":
            return again(with_every(city, cancelled=lambda deal: deal.cancelled and deal.day))
        case "E08", "등기일자가 아니라 계약일로 달을 고름":
            return again(with_every(city, registered=lambda deal: deal.registered and deal.day))
        case "E11", _:
            assert mistake == f"꼭 {said['n']}일인 거래를 빠뜨림"
            return again(with_every(city, cancelled=lambda d: d.cancelled and d.cancelled + timedelta(days=1)))
        case "E13", "해제되지 않은 거래까지 넣음":
            return again(with_every(city, cancelled=lambda deal: deal.day))
        case "E14", _:
            assert mistake == f"꼭 {said['n']}일인 거래를 넣음"
            return again(with_every(city, registered=lambda d: d.registered and d.registered + timedelta(days=1)))
    raise AssertionError(f"{question.id}의 함정을 흉내 낼 줄 모릅니다: {mistake}")


def test_traps_make_the_mistake_they_name(city: City) -> None:
    # 함정 SQL이 이름대로의 실수를 저지르는지 본다. 채점기를 만들면 이 답을 틀렸다고 하는지로 채점기를 시험한다.
    tied = []
    for question in city.questions:
        for trap in question.traps:
            try:
                expected = wrong_answer(city, question, trap.mistake)
            except AssertionError as exc:
                if "동률" not in str(exc):
                    raise
                tied.append(question.id)  # 정답에는 동률이 없지만, 실수한 답에는 있을 수 있다
                continue
            answer = replace(question, rows=city.tool.run(trap.sql).rows)
            assert rows_differ(answer, expected) == [], f"{question.id} {trap.mistake}"
    assert len(tied) < 10


def first_draft(city: City, template_id: str) -> Draft:
    """버리는 규칙을 걸기 전의 초안 하나."""
    for attempt in range(1_000):
        try:
            return TEMPLATES[template_id].fill(Draw(city.pool, SEED, template_id, attempt))
        except Rejected:
            continue
    raise AssertionError(f"{template_id}의 초안을 만들지 못했습니다")


def test_every_average_and_ratio_counts_its_base(city: City) -> None:
    for template_id in TEMPLATES:
        draft = first_draft(city, template_id)
        assert any(kind is Kind.REAL for kind, _ in draft.columns) == (draft.base is not None), template_id


RANKED = ("C01", "C02", "C03", "C04", "C07", "C09", "C10", "C11", "C13", "C14", "D04", "E03")


def test_rankings_look_one_row_further_for_ties(city: City) -> None:
    drafts = {template_id: first_draft(city, template_id) for template_id in TEMPLATES}
    assert tuple(sorted(i for i, draft in drafts.items() if draft.ranking is not None)) == RANKED
    for template_id in RANKED:
        gold, longer = (city.tool.run(sql).rows for sql in (drafts[template_id].sql, drafts[template_id].ranking))
        assert longer[: len(gold)] == gold
        # C13은 셋을 모두 줄 세우므로 더 볼 줄이 없다.
        assert len(longer) == len(gold) + (template_id != "C13"), template_id


def test_question_text_says_how_it_is_graded(city: City) -> None:
    for question in city.questions:
        text = question.question
        digits = {column.digits for column in question.columns if column.kind is Kind.REAL}
        assert digits <= {0, 1}
        assert (0 in digits) == ("정수로 반올림" in text), question.id
        assert (1 in digits) == ("소수 첫째 자리까지 반올림" in text), question.id
        # 달과 해를 적은 열만 채점하지 않는다. 거래유형을 적는 E10은 채점한다.
        labels = [column.kind is Kind.LABEL for column in question.columns]
        assert any(labels) == ("한 행씩" in text and question.id != "E10"), question.id
        assert not any(labels[1:]), question.id


def test_rules_left_to_the_prompt_are_written_down(city: City) -> None:
    for question in city.questions:
        text, rules = question.question, set(question.rules)
        if question.status is Status.OUT_OF_SCOPE:
            assert not rules
            continue
        assert (WHOLE_AREA in rules) == bool(re.search(r"전용 \d+㎡", text)), question.id
        assert (PYEONG in rules) == bool(re.search(r"\d+평", text)), question.id
        assert (FIND_APT in rules) == ("'" in text or question.id == "A11"), question.id
        assert (ZERO_IS_ANSWER in rules) == (question.id == "B14")


def test_status_of_the_last_category(city: City) -> None:
    status = {question.id: question.status for question in city.questions}
    assert all(status[i] is Status.OUT_OF_SCOPE for i in ("F01", "F02", "F03", "F04", "F05", "F06", "F07"))
    assert all(status[i] is Status.NO_MATCH for i in ("F08", "F09", "F10", "F11", "F12", "F13", "F14"))
    assert Counter(status.values())[Status.ANSWERED] == 70
    zero = [q.id for q in city.questions if q.status is Status.ANSWERED and any(0 in row for row in q.rows)]
    assert zero == ["B14"]


def test_apts_are_called_as_the_template_says(city: City) -> None:
    names = {deal.name for deal in city.deals}
    for question in city.questions:
        assert set(re.findall(r"'([^']+)'", question.question)) <= names, question.id
    # A11만 괄호와 띄어쓰기를 뺀 이름으로 부른다.
    (question,) = (q for q in city.questions if q.id == "A11")
    said = READERS["A11"][0].fullmatch(question.question)
    in_dong = {deal.name for deal in city.deals if (deal.gu, deal.dong) == (said["gu"], said["dong"])}
    assert said["apt"] not in in_dong and said["apt"] in {squeeze(name) for name in in_dong}


# 값 뽑기


# 물을 수 있는 기간을 따로 정한 틀의 첫날과 마지막 날. 값이 있기 시작한 계약분은 거래유형과 중개사 소재지가
# 2021-11, 등기일자가 2023-01, 매도자와 매수자의 구분이 2024-01이다. 전년과 견주는 틀은 전년 자료가 있어야 한다.
ASKED_DAYS = {
    "A08": ("2020-01-01", "2025-12-31"),
    "B05": ("2022-01-01", "2026-09-30"),
    "B06": ("2024-01-01", "2025-12-31"),
    "B13": ("2022-01-01", "2025-12-31"),
    "B14": ("2021-11-01", "2026-10-31"),
    "C10": ("2022-01-01", "2025-12-31"),
    "C11": ("2023-01-01", "2025-12-31"),
    "D05": ("2021-01-01", "2025-12-31"),
    "D08": ("2020-01-01", "2025-12-31"),
    "D12": ("2021-01-01", "2026-10-31"),
    "E05": ("2023-01-01", "2025-12-31"),
    "E06": ("2025-01-01", "2026-09-30"),
    "E07": ("2020-06-01", "2026-10-31"),
    "E08": ("2023-06-01", "2026-10-31"),
    "E10": ("2022-01-01", "2025-12-31"),
    "E14": ("2023-01-01", "2025-12-31"),
    "F07": ("2025-01-01", "2026-10-31"),
    "F13": ("2024-01-01", "2026-09-30"),
    "F14": ("2022-01-01", "2026-09-30"),
}


def asked_days(template_id: str, question: str) -> list[date]:
    """질문이 묻는 기간의 첫날과 마지막 날."""
    if template_id == "F07":  # 범위 밖 문항이라 다시 세지 않는다. 기간이 없는 글도 있다
        whens = re.findall(r"^\d{4}년 \d{1,2}월", question)
    else:
        said = READERS[template_id][0].fullmatch(question).groupdict()
        month = f" {said['month']}월" if "month" in said else ""
        whens = [said["when"]] if "when" in said else [f"{said['year']}년{month}"]
        whens += [f"{said['second']}년"] if "second" in said else []
    return [day for when in whens for day in days_of(when)]


@pytest.mark.parametrize("template_id", sorted(ASKED_DAYS))
def test_templates_ask_only_where_there_are_values(city: City, template_id: str) -> None:
    days = set()
    for attempt in range(1_000):
        try:
            draft = TEMPLATES[template_id].fill(Draw(city.pool, "기간", template_id, attempt))
        except Rejected:
            continue
        days.update(asked_days(template_id, draft.question))
    assert (str(min(days)), str(max(days))) == ASKED_DAYS[template_id]


def test_one_size_is_asked_only_where_there_are_several(city: City) -> None:
    # B12는 단지의 면적 하나를 묻는다. 그 기간에 거래된 면적이 하나뿐이면 면적을 보지 않아도 맞는다.
    sizes = set()
    for attempt in range(300):
        try:
            draft = TEMPLATES["B12"].fill(Draw(city.pool, "면적", "B12", attempt))
        except Rejected:
            continue
        said = READERS["B12"][0].fullmatch(draft.question)
        deals = city.book.of_complex(said["gu"], said["dong"], said["apt"], said["when"])
        sizes.add(len({int(deal.area) for deal in deals}))
    assert min(sizes) == 2


def test_yearly_averages_are_asked_of_complexes_busy_every_year(city: City) -> None:
    # D08은 단지 하나의 평균을 해마다 묻는다. 세 해 모두 10건 이상 거래된 단지에서만 고른다.
    fewest = set()
    for attempt in range(300):
        try:
            draft = TEMPLATES["D08"].fill(Draw(city.pool, "세 해", "D08", attempt))
        except Rejected:
            continue
        said = READERS["D08"][0].fullmatch(draft.question)
        deals = city.book.of_complex(said["gu"], said["dong"], said["apt"], said["when"])
        fewest.add(min(Counter(deal.day.year for deal in deals).values()))
    assert min(fewest) == 10


def test_empty_months_are_asked_only_of_busy_dongs(city: City) -> None:
    # F11은 해제된 거래만 있던 달을 묻는다. 거래가 드문 동은 그런 달이 흔해서, 여섯 해에 30건 이상인 동에서만 고른다.
    trades = Counter((deal.gu, deal.dong) for deal in city.book.live(str(FULL_YEARS)))
    asked = set()
    for attempt in range(1_000):
        with suppress(Rejected):
            draft = TEMPLATES["F11"].fill(Draw(city.pool, "빈 달", "F11", attempt))
            said = READERS["F11"][0].fullmatch(draft.question)
            asked.add((said["gu"], said["dong"]))
    assert len(asked) > 10
    assert min(trades[place] for place in asked) >= 30
    assert min(trades.values()) < 30


def test_missing_size_is_missing_from_every_deal(city: City) -> None:
    # F12는 단지에 없는 면적을 묻는다. 해제된 거래나 2026년의 거래에만 있는 면적도 묻지 않는다.
    sizes, asked = defaultdict(set), 0
    for deal in city.deals:
        sizes[deal.seq].add(int(deal.area))
    for attempt in range(300):
        with suppress(Rejected):
            draft = TEMPLATES["F12"].fill(Draw(city.pool, "없는 면적", "F12", attempt))
            said = READERS["F12"][0].fullmatch(draft.question)
            assert int(said["size"]) not in sizes[city.book.complex(said["gu"], said["dong"], said["apt"])]
            asked += 1
    assert asked > 10


class Spy(Draw):
    """고를 목록을 남겨 두는 Draw."""

    def pick[T](self, options: Sequence[T], *, what: str = "값") -> T:
        self.options = list(options)
        return super().pick(options, what=what)


def expected_apts(city: City, gu: str, period: Period, *, respell: bool) -> set[str]:
    """draw.py에 글로 적은 규칙대로, SQL 없이 고른 단지 번호들."""
    here = [deal for deal in city.deals if deal.gu == gu]
    trades = Counter(d.seq for d in here if d.cancelled is None and period.start <= d.day < period.end)
    homes = defaultdict(set)
    for deal in city.deals:
        homes[deal.seq].add(deal.gu)
    found = set()
    for seq, dong, name in {(deal.seq, deal.dong, deal.name) for deal in here}:
        called = squeeze(name) if respell else name
        same_dong = {(d.seq, squeeze(d.name) if respell else d.name) for d in here if d.dong == dong}
        if (
            trades[seq] >= 10
            and len(homes[seq]) == 1
            and "은마" not in name
            and "(" not in called
            and (called != name if respell else True)
            and sum(called in other for _, other in same_dong) == 1
        ):
            found.add(seq)
    return found


@pytest.mark.parametrize("respell", [False, True])
def test_apts_are_busy_and_found_by_name(city: City, respell: bool) -> None:
    period = FULL_YEARS if respell else year(2023)
    sizes = []
    for region in SEOUL_GU:
        spy = Spy(city.pool, SEED, "A10", 0)
        try:
            spy.apt(region.sgg_nm, period, respell=respell)
        except Rejected:
            pass
        assert {apt.seq for apt in spy.options} == expected_apts(city, region.sgg_nm, period, respell=respell)
        assert all(apt.called == (squeeze(apt.name) if respell else apt.name) for apt in spy.options)
        sizes.append(len(spy.options))
    assert max(sizes) > 3


def test_special_complexes_are_in_the_city_but_never_drawn(city: City) -> None:
    names = {deal.name for deal in city.deals if deal.gu == "강남구"}
    assert {"은마", "걸친마을"} <= names
    spy = Spy(city.pool, SEED, "A10", 0)
    spy.apt("강남구", FULL_YEARS)
    assert not {"은마", "걸친마을"} & {apt.name for apt in spy.options}


def test_dongs_have_enough_trades(city: City) -> None:
    sizes = set()
    for region, period in product(SEOUL_GU, (FULL_YEARS, *map(year, range(2020, 2026)))):
        spy = Spy(city.pool, SEED, "A07", 0)
        with suppress(Rejected):  # 30건 이상인 동이 없는 구와 해도 있다. 그때는 목록이 비어 있어야 한다
            spy.dong(region.sgg_nm, period)
        n = Counter(deal.dong for deal in city.book.live(str(period), region.sgg_nm))
        assert spy.options == sorted(dong for dong, trades in n.items() if trades >= 30)
        sizes.update(n.values())
    assert {29, 30} <= sizes


def test_lists_to_pick_from_are_sorted_by_the_query(city: City) -> None:
    # 정렬을 빠뜨려도 PostgreSQL이 고른 방법에 따라 우연히 정렬돼 나올 수 있다. 그러면 다른 PC에서 다른 문항이 나온다.
    lists = set()

    class Listener(Pool):
        def rows(self, query: str) -> list[tuple]:
            found = super().rows(query)
            if len(found) > 1:
                lists.add(query)
            return found

    pool = Listener(city.db.agent)
    for (template_id, template), attempt in product(TEMPLATES.items(), range(3)):
        with suppress(Rejected):
            template.fill(Draw(pool, SEED, template_id, attempt))
    assert len(lists) > 20
    assert [query for query in lists if " ORDER BY " not in query.replace("\n", " ")] == []


# 버리는 규칙


def settled(city: City, draft: Draft) -> Question:
    return settle(Template("A01", "시험용", lambda _: draft), draft, city.pool, city.tool)


ONE = Draft("하나?", "SELECT 1 AS n", (INT,))


@pytest.mark.parametrize(
    ("draft", "reason"),
    [
        (replace(ONE, needs=(("있음", "SELECT 1"), ("없음", "SELECT 0"))), r"갖춰야 할 조건이 없음\(없음\)"),
        (replace(ONE, base="SELECT 9"), "바탕이 된 거래가 적음"),
        (replace(ONE, base="SELECT 4", min_base=5), "바탕이 된 거래가 적음"),
        (replace(ONE, sql="SELECT generate_series(1, 13) AS n", row_count=13), "12행을 넘음"),
        (replace(ONE, row_count=2), "행 수가 질문이 말한 것과 다름"),
        (replace(ONE, sql="SELECT 1 AS n WHERE false"), "행 수가 질문이 말한 것과 다름"),
        (replace(ONE, sql="SELECT 1 AS n, NULL::int AS m", columns=(INT, INT)), "빈 값이 있음"),
        (replace(ONE, sql="SELECT 1 AS n, 0 AS m", columns=(INT, INT)), "정답에 0이 있음"),
        (replace(ONE, rules=(ZERO_IS_ANSWER,)), "맞는 거래가 있음"),
        (replace(ONE, status=Status.NO_MATCH), "맞는 거래가 있음"),
        (replace(ONE, ranking="SELECT * FROM (VALUES ('가', 3), ('나', 2), ('다', 2)) AS v (a, b)"), "순위에 동률"),
    ],
)
def test_rejections(city: City, draft: Draft, reason: str) -> None:
    with pytest.raises(Rejected, match=reason):
        settled(city, draft)


def test_values_at_the_edge_of_the_rules_are_kept(city: City) -> None:
    twelve = replace(ONE, sql="SELECT generate_series(1, 12) AS n", row_count=12, base="SELECT 10")
    assert len(settled(city, twelve).rows) == 12
    assert settled(city, replace(ONE, base="SELECT 5", min_base=5)).rows == ((1,),)
    assert settled(city, replace(ONE, sql="SELECT 0 AS n", rules=(ZERO_IS_ANSWER,))).rows == ((0,),)
    assert settled(city, replace(ONE, sql="SELECT 0 AS n", status=Status.NO_MATCH)).status is Status.NO_MATCH
    strict = replace(ONE, ranking="SELECT * FROM (VALUES ('가', 3), ('나', 2), ('다', 1)) AS v (a, b)")
    assert settled(city, strict).rows == ((1,),)


def test_ranking_ties_are_seen_at_the_digits_of_the_question(city: City) -> None:
    close = Draft(
        "가장 높은 곳?",
        "SELECT '가' AS a, 10.04 AS b",
        (TEXT, real(1)),
        base="SELECT 10",
        ranking="SELECT * FROM (VALUES ('가', 10.04), ('나', 9.96)) AS v (a, b)",
    )
    with pytest.raises(Rejected, match="순위에 동률"):
        settled(city, close)
    assert settled(city, replace(close, columns=(TEXT, real(2)))).rows == (("가", 10.04),)


def test_a_trap_with_the_same_answer_is_rejected(city: City) -> None:
    draft = Draft("하나?", "SELECT 12.25 AS n", (real(1),), base="SELECT 10")
    with pytest.raises(Rejected, match=r"함정 SQL의 답이 정답과 같음\(반올림이 같은 값\)"):
        settled(city, replace(draft, traps=[]).trap("반올림이 같은 값", "12.25", "12.21"))
    kept = settled(city, replace(draft, traps=[]).trap("다른 값", "12.25", "12.36"))
    assert [trap.sql for trap in kept.traps] == ["SELECT 12.36 AS n"]
    with pytest.raises(ValueError, match="함정을 만들 곳"):
        draft.trap("없는 곳을 바꿈", "13.25", "12.36")


@pytest.mark.parametrize(
    ("gold", "trap"),
    [
        ("35.54", "35.47"),  # 두 값은 0.05 넘게 다르지만, 적은 35.5가 정답과 같다고 채점된다
        ("12.24", "12.26"),  # 적은 12.3은 정답과 다르지만 SQL의 값은 같다고 채점된다
        ("12.31", "12.25"),  # 반 단위인 12.25를 올려 적으면 정답과 같다
        ("12.19", "12.25"),  # 반 단위인 12.25를 짝수로 적으면(12.2) 정답과 같다
    ],
)
def test_a_trap_whose_written_answer_is_right_is_rejected(city: City, gold: str, trap: str) -> None:
    draft = Draft("하나?", f"SELECT {gold} AS n", (real(1),), base="SELECT 10").trap("실수", gold, trap)
    with pytest.raises(Rejected, match=r"함정 SQL의 답이 정답과 같음\(실수\)"):
        settled(city, draft)
    # 파일을 확인할 때도 같은 규칙으로 알린다.
    question = replace(settled(city, replace(draft, traps=[])), traps=tuple(draft.traps))
    assert set_problems(city.tool, [question]) == ["A01: 1번째 함정 SQL의 답이 정답과 같습니다."]


@pytest.mark.parametrize("query", ["SELECT nothing FROM apt_trade", "SELECT generate_series(1, 51) AS n"])
def test_a_broken_template_stops_the_build(city: City, query: str) -> None:
    with pytest.raises(QuestionSetError, match="SQL"):
        settled(city, replace(ONE, sql=query))


def test_column_rules_must_fit_the_sql(city: City) -> None:
    # 채점하는 방법을 열보다 적게 적은 틀이 열 하나를 말없이 빼놓지 않게 한다.
    with pytest.raises(ValueError, match="zip"):
        settled(city, replace(ONE, sql="SELECT 1 AS n, 2 AS m"))


@pytest.mark.parametrize("trap", ["SELECT 2 AS n", "SELECT 1 AS n, 2 AS m, 3 AS k", "SELECT 1 AS n WHERE false"])
def test_a_trap_must_have_as_many_columns_as_the_answer(city: City, trap: str) -> None:
    # 열의 수가 다르면 검수 파일과 가짜 답 시험이 함정의 답을 정답의 열에 맞춰 적지 못하고 멈춘다. 행이 없어도 알린다.
    two = replace(ONE, sql="SELECT 1 AS n, 2 AS m", columns=(INT, INT), traps=[]).trap_sql("실수", trap)
    with pytest.raises(QuestionSetError, match=r"A01: 함정 SQL의 열이 [13]개입니다\. 정답처럼 2개여야 합니다\(실수\)"):
        settled(city, two)


def test_same_with_cancelled_is_recorded(city: City) -> None:
    one_day = "FROM apt_trade_not_cancelled AS t WHERE t.deal_date = DATE '{}'"
    days = Counter(deal.day for deal in city.deals)
    cancelled = {deal.day for deal in city.deals if deal.cancelled}
    clean = next(day for day in days if day not in cancelled)
    mixed = next(day for day in days if day in cancelled and city.book.live(f"{day.year}년"))

    def same(sql: str) -> bool | None:
        return settled(city, replace(ONE, sql=sql)).same_with_cancelled

    assert same("SELECT count(*) AS n " + one_day.format(clean)) is True
    assert same("SELECT count(*) + 1 AS n " + one_day.format(mixed)) is False
    assert same("SELECT 1 AS n") is None
    # 해제된 거래를 넣은 값이 달라도, 질문이 정한 자릿수로 적으면 정답과 같다고 채점되면 같은 답이다.
    live = len([deal for deal in city.deals if deal.day == mixed and not deal.cancelled])
    close = f"SELECT CASE WHEN count(*) = {live} THEN 35.54 ELSE 35.47 END AS n " + one_day.format(mixed)
    rounded = settled(city, replace(ONE, sql=close, columns=(real(1),), base="SELECT 10"))
    assert (rounded.rows, rounded.same_with_cancelled) == (((35.54,),), True)
    assert set_problems(city.tool, [rounded]) == []


def test_drawing_again_until_a_value_survives(city: City, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[int] = []

    def fourth_time(d: Draw) -> Draft:
        seen.append(d.pick(range(1_000_000)))
        if len(seen) < 4:
            raise Rejected("아직" if len(seen) < 3 else "거의")
        return ONE

    kept = draw_question(Template("A01", "시험용", fourth_time), SEED, city.pool, city.tool)
    assert kept.rejected == {"아직": 2, "거의": 1}
    assert len(set(seen)) == 4  # 시도마다 다른 난수를 쓴다

    def never(d: Draw) -> Draft:
        raise Rejected("언제나")

    monkeypatch.setattr(build, "MAX_ATTEMPTS", 5)
    with pytest.raises(QuestionSetError, match=r"A01: 5번을 뽑아도 쓸 값이 없습니다.*'언제나': 5"):
        draw_question(Template("A01", "시험용", never), SEED, city.pool, city.tool)


# 확인


def test_check_finds_what_changed(city: City) -> None:
    questions = {question.id: question for question in city.questions}
    count, ratio = questions["A01"], questions["E02"]
    assert set_problems(city.tool, city.questions) == []

    def problems(question: Question) -> str:
        return "\n".join(set_problems(city.tool, [question]))

    different = "정답 SQL의 결과가 파일의 정답과 다릅니다."
    assert problems(replace(count, rows=((count.rows[0][0] + 1,),))) == f"A01: {different}"
    # 반올림하면 같은 값이라도 파일의 값과 다르면 알린다. 같은 데이터가 아니라는 뜻이다.
    assert problems(replace(ratio, rows=((ratio.rows[0][0] + 1e-9,),))) == f"E02: {different}"
    assert problems(replace(count, columns=(replace(count.columns[0], name="다른 이름"),))) == f"A01: {different}"
    same_answer = replace(count.traps[0], sql=count.sql)
    assert problems(replace(count, traps=(same_answer,))) == "A01: 1번째 함정 SQL의 답이 정답과 같습니다."
    assert "해제된 거래를 넣었을 때" in problems(replace(count, same_with_cancelled=True))
    # SQL의 오류 글에는 SQL이 들어 있다. 화면에 시험 문항이 드러나지 않게 번호만 알린다.
    broken = "A01: SQL이 오류를 냈거나 결과가 도구의 행 수 제한을 넘었습니다."
    assert problems(replace(count, sql="SELECT 없는_열 FROM region")) == broken
    assert problems(replace(count, traps=(replace(count.traps[0], sql="SELECT 1/0"),))) == broken


# 명령줄


def test_commands_from_build_to_review(
    city: City, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    use_agent_env(city.db, monkeypatch)
    folder, out = tmp_path / "questions", tmp_path / "data" / "review"
    build_args = ["build", "--set", "v0.2", "--seed", "명령줄", "--dir", str(folder)]
    assert main(build_args) == 0

    # 다른 seed로 만든 84문항도 다시 센 값과 같다.
    parts = {split: load_questions(questions_path(folder, split)) for split in ("dev", "test")}
    questions = [*parts["dev"], *parts["test"]]
    assert problems_of(questions, city.book) == []
    assert {question.id for question in parts["dev"]} == dev_ids("명령줄", "v0.2")
    assert len(parts["test"]) == 60
    # seed가 다르면 문항도 다르다. 고를 값이 적은 틀(F02의 지역처럼)에서는 우연히 같을 수 있다.
    assert len({q.question for q in questions} & {q.question for q in city.questions}) < 10

    # 만든 기록은 dev와 시험이 따로다. dev의 기록에는 시험 문항의 번호도 버린 사유도 없다.
    records = {split: json.loads(record_path(folder, split).read_text(encoding="utf-8")) for split in parts}
    for split, record in records.items():
        assert (record["set"], record["seed"], record["split"]) == ("v0.2", "명령줄", split)
        assert set(record["draws"]) == {question.id for question in parts[split]}
        assert record["questions"] == len(parts[split])
        assert record["with_sql"] == sum(question.sql is not None for question in parts[split])
        assert record["traps"] == sum(len(question.traps) for question in parts[split])
        assert record["data"]["trades"] == len(city.trades)
        assert record["data"]["cancelled"] == sum(trade.cdeal_type is not None for trade in city.trades)
        assert record["rejected"] == sum(sum(draw["rejected"].values()) for draw in record["draws"].values())
    assert [records[split]["questions"] for split in ("dev", "test")] == [24, 60]
    assert sum(record["with_sql"] for record in records.values()) == 77
    assert sum(record["traps"] for record in records.values()) == 76
    assert {key: value for key, value in records["dev"].items() if key in ("set", "seed", "made_at", "data")} == {
        key: value for key, value in records["test"].items() if key in ("set", "seed", "made_at", "data")
    }

    # 이미 있으면 다시 만들지 않는다.
    before = {path.name: path.read_bytes() for path in folder.iterdir()}
    assert main(build_args) == 1
    assert {path.name: path.read_bytes() for path in folder.iterdir()} == before

    capsys.readouterr()
    assert main(["check", "--set", "v0.2", "--dir", str(folder)]) == 0
    said = capsys.readouterr().err
    assert "84문항 확인: 정답 SQL 77개의 결과가" in said and "함정 SQL 76개의 답은" in said

    assert main(["review", "--set", "v0.2", "--dir", str(folder), "--out", str(out)]) == 0
    texts = {split: (out / f"{split}.md").read_text(encoding="utf-8") for split in parts}
    for split, other in (("dev", "test"), ("test", "dev")):
        assert all(question.question in texts[split] for question in parts[split])
        assert not any(question.question in texts[split] for question in parts[other])
        assert all(question.sql in texts[split] for question in parts[split] if question.sql)
        assert all(f"함정: {trap.mistake}" in texts[split] for q in parts[split] for trap in q.traps)
        same = [q for q in parts[split] if q.same_with_cancelled and q.status is Status.ANSWERED]
        assert texts[split].count("이 문항은 그 실수를 잡지 못한다") == len(same)
        for status in (Status.NO_MATCH, Status.OUT_OF_SCOPE):
            told = f"정답: **{STATUS_LABELS[status]}** (status만 채점한다)"
            assert texts[split].count(told) == sum(q.status is status for q in parts[split])
        assert texts[split].count("(status만 채점한다)") == sum(q.status is not Status.ANSWERED for q in parts[split])
        assert texts[split].startswith(f"# 검수: v0.2 {'dev' if split == 'dev' else '시험'} {len(parts[split])}문항\n")
        assert texts[split].count("질문에 적지 않은 규칙:") == sum(bool(q.rules) for q in parts[split])
        for rule, meaning in RULE_MEANINGS.items():
            assert (f"\n- {rule}: {meaning}\n" in texts[split]) == any(rule in q.rules for q in parts[split])
    assert "이 파일을 열지 않는다" in texts["test"] and "이 파일을 열지 않는다" not in texts["dev"]

    # 두 파일에서 정답을 하나씩 바꾸면 check가 둘을 모두 말하고 멈춘다.
    changed = []
    for split, part in parts.items():
        first = next(q for q in part if q.columns and q.columns[0].kind is Kind.INT)
        wrong = replace(first, rows=((first.rows[0][0] + 1, *first.rows[0][1:]), *first.rows[1:]))
        dump_questions(questions_path(folder, split), [wrong if q is first else q for q in part])
        changed.append(first.id)
    capsys.readouterr()
    assert main(["check", "--dir", str(folder)]) == 1
    said = capsys.readouterr().err
    assert all(f"{question_id}: 정답 SQL의 결과가 파일의 정답과 다릅니다." in said for question_id in changed)
    assert "다른 점이 2개입니다" in said


def test_command_name_is_required(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        main([])
    assert "required: command" in capsys.readouterr().err


def test_commands_stop_on_a_db_with_other_data(
    agent_env: AgentDb, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["build", "--dir", str(tmp_path / "questions")]) == 1
    assert "거래가 한 건도 없습니다" in capsys.readouterr().err
    assert not (tmp_path / "questions").exists()
