"""v0.3 세트의 뼈대와, 종류 H(프롬프트가 정하지 않은 곳)의 틀을 본다.

가짜 도시(fake_city.py)에서 문항을 만들고, 질문 글을 정규식으로 읽어 거래 목록에서 SQL 없이 다시 센 값과 견준다.
틀이 보려는 상황(자료에 없는 단지, 0이 되는 합계, 값이 같은 순위, 거래가 없는 묶음, 50행을 넘는 표, 두 구에 걸친
단지)이 뽑힌 값에서 실제로 벌어지는지도 다시 세면서 본다. 벌어지지 않으면 AssertionError로 알린다.

80문항을 질문 글만 읽고 다시 세는 일은 정답 대조에서 따로 한다. 여기의 다시 세기는 틀을 쓴 쪽이 제 SQL을 보는 것이다.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import AgentDb, temporary_agent, temporary_schema
from fake_city import load_city, make_city
from recount import APT, DONG, GU, WHEN, Book, Deal, Row, days_of, deals_of, is_direct, mean, percent, rows_differ

from real_estate_qa_agent.answer import Status
from real_estate_qa_agent.errors import QuestionSetError
from real_estate_qa_agent.questions import (
    SEEDS,
    SET_LETTERS,
    SET_VERSION,
    SET_VERSIONS,
    build,
    questions_dir,
    questions_path,
    record_path,
)
from real_estate_qa_agent.questions import draft as draft_module
from real_estate_qa_agent.questions.build import (
    Drawn,
    build_records,
    check_templates,
    dev_groups,
    dev_ids,
    draw_question,
    settle,
    write_set,
)
from real_estate_qa_agent.questions.compare import same_value
from real_estate_qa_agent.questions.draft import (
    CATEGORIES,
    EMPTY_GROUPS,
    FIND_APT,
    INT,
    LABEL,
    LIVE_ONLY,
    MEDIAN_DIGITS,
    NO_SUCH_APT,
    OVER_FIFTY,
    PYEONG,
    RULE_MEANINGS,
    TEMPLATES,
    TEXT,
    TIES,
    TWO_GU_APT,
    UNSAID_DIGITS,
    ZERO_TOTAL,
    Draft,
    Template,
    real,
)
from real_estate_qa_agent.questions.draw import Draw, Period, Pool, Rejected
from real_estate_qa_agent.questions.review import build_review
from real_estate_qa_agent.questions.spec import Column, Kind, Question, RowOrder, load_questions
from real_estate_qa_agent.questions.templates import h_unsettled, templates_of
from real_estate_qa_agent.questions.templates.h_unsettled import MADE_UP_NAMES, median_of
from real_estate_qa_agent.regions import SEOUL_GU
from real_estate_qa_agent.sqltool import SqlTool

# 세트를 굳힐 때 쓰는 seed(SEEDS)는 여기서 쓰지 않는다. 그 seed로 나올 문항을 미리 보지 않으려는 것이다.
SEED = "가짜 도시"
H = {template_id: template for template_id, template in templates_of("v0.3").items() if template_id[0] == "H"}
FULL = [f"{letter}{n:02d}" for letter in "GHIJK" for n in range(1, 25 if letter == "H" else 15)]


# 뼈대: 세트의 판, 종류, dev 나누기


def test_each_set_has_its_own_letters_seed_and_folder() -> None:
    assert SET_VERSIONS == ("v0.2", "v0.3")
    assert SET_VERSION == "v0.3"
    assert SET_LETTERS == {"v0.2": "ABCDEF", "v0.3": "GHIJK"}
    assert set(SEEDS) == set(SET_VERSIONS)
    assert SEEDS["v0.2"] == "20261222"  # 굳힌 v0.2 문항을 만든 seed다. 바꾸면 v0.2의 확인 명령이 다른 dev를 고른다
    assert len(set(SEEDS.values())) == len(SEEDS)
    assert questions_dir("v0.2") == Path("questions/v0.2")
    assert questions_dir() == Path("questions/v0.3")
    assert questions_path(Path("어디"), "test") == Path("어디/test.jsonl")
    assert record_path(Path("어디"), "dev") == Path("어디/build_dev.json")
    assert record_path(Path("어디"), "test") == Path("어디/build_test.json")


def test_templates_belong_to_one_set_by_their_first_letter() -> None:
    old, new = templates_of("v0.2"), templates_of("v0.3")
    assert len(old) == 84
    assert {template_id[0] for template_id in old} == set("ABCDEF")
    assert len(FULL) == 80
    assert list(new) == FULL
    assert set(old) | set(new) == set(TEMPLATES)
    assert set(CATEGORIES) == set("ABCDEFGHIJK")
    assert len(set(CATEGORIES.values())) == len(CATEGORIES)


def test_a_kind_registers_its_own_rules(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(draft_module, "RULE_MEANINGS", dict(RULE_MEANINGS))
    assert draft_module.rule("시험용 규칙", "뜻") == "시험용 규칙"
    assert draft_module.RULE_MEANINGS["시험용 규칙"] == "뜻"
    assert list(draft_module.RULE_MEANINGS)[-1] == "시험용 규칙"
    assert draft_module.rule("시험용 규칙", "뜻") == "시험용 규칙"  # 같은 뜻으로 다시 적는 것은 받는다
    with pytest.raises(ValueError, match="다른 뜻으로 이미"):
        draft_module.rule(LIVE_ONLY, "다른 뜻")
    with pytest.raises(ValueError, match="다른 뜻으로 이미"):
        draft_module.rule("시험용 규칙", "또 다른 뜻")


def test_dev_of_v03_takes_one_from_each_situation() -> None:
    groups = dev_groups("v0.3")
    assert sorted(i for members, _ in groups.values() for i in members) == FULL
    assert sum(wanted for _, wanted in groups.values()) == 24
    dev = dev_ids("시험용 seed", "v0.3")
    assert len(dev) == 24
    assert Counter(i[0] for i in dev) == {"G": 4, "H": 8, "I": 4, "J": 4, "K": 4}
    # H는 정답 규칙의 상황마다 틀이 셋이고 그 가운데 하나가 dev다. 시험에는 상황마다 둘이 남는다.
    assert sorted((int(i[1:]) - 1) // 3 for i in dev if i[0] == "H") == list(range(8))
    assert len(dev & {"I01", "I02", "I03"}) == 1
    assert len(dev & {f"K{n:02d}" for n in range(1, 7)}) == 2
    assert len(dev & {"K07", "K08", "K09"}) == 1
    assert len(dev & {f"K{n:02d}" for n in range(10, 15)}) == 1
    assert dev_ids("시험용 seed", "v0.3") == dev
    assert len({dev_ids(f"seed {n}", "v0.3") for n in range(20)}) > 15


def test_dev_of_v02_is_what_was_frozen() -> None:
    frozen = {
        json.loads(line)["id"] for line in questions_path(questions_dir("v0.2"), "dev").read_text("utf-8").splitlines()
    }
    assert dev_ids(SEEDS["v0.2"], "v0.2") == frozen
    check_templates("v0.2")


def test_a_set_with_missing_or_stray_templates_is_not_built(monkeypatch: pytest.MonkeyPatch) -> None:
    check_templates("v0.3")
    for wrong in ([i for i in FULL if i != "H05"], [*FULL, "H25"], [i for i in FULL if i != "K09"], [*FULL, "I15"]):
        monkeypatch.setattr(build, "templates_of", lambda version, wrong=wrong: dict.fromkeys(wrong))
        with pytest.raises(QuestionSetError, match=r"v0\.3 세트의 틀이 정한 것과 다릅니다"):
            check_templates("v0.3")


# 가짜 도시


@dataclass(frozen=True)
class City:
    deals: list[Deal]
    book: Book
    db: AgentDb
    pool: Pool
    tool: SqlTool
    drawn: dict[str, Drawn]

    @property
    def questions(self) -> dict[str, Question]:
        return {template_id: item.question for template_id, item in self.drawn.items()}


@pytest.fixture(scope="module")
def city() -> Iterator[City]:
    with temporary_schema() as owner, temporary_agent(owner) as agent_db:
        trades = make_city()
        load_city(owner, trades)
        deals = deals_of(trades)
        pool, tool = Pool(agent_db.agent), SqlTool(agent_db.agent)
        drawn = {template_id: draw_question(template, SEED, pool, tool) for template_id, template in H.items()}
        yield City(deals, Book(deals), agent_db, pool, tool, drawn)


# 뼈대: 버리는 규칙


def settled(city: City, draft: Draft) -> Question:
    return settle(Template("H01", "시험용", lambda _: draft), draft, city.pool, city.tool)


ONE = Draft("하나?", "SELECT 1 AS n", (INT,))
BY_MONTH = "SELECT * FROM (VALUES ('1월', {}), ('2월', {}), ('3월', {})) AS v (month, n) ORDER BY 1"


def test_a_total_of_zero_is_kept_only_where_the_template_asks_for_it(city: City) -> None:
    zero = replace(ONE, sql="SELECT 0 AS n, 0.0 AS share", columns=(INT, real(1)))
    with pytest.raises(Rejected, match="정답에 0이 있음"):
        settled(city, zero)
    kept = settled(city, replace(zero, zero=True))
    assert kept.status is Status.ANSWERED
    assert kept.rows == ((0, 0),)
    with pytest.raises(Rejected, match="맞는 거래가 있음"):
        settled(city, replace(zero, sql="SELECT 0 AS n, 0.1 AS share", zero=True))


def test_a_table_with_gaps_needs_a_gap(city: City) -> None:
    table = replace(ONE, columns=(LABEL, INT), row_count=3)
    for filled in ("0", "NULL::int"):
        kept = settled(city, replace(table, sql=BY_MONTH.format(4, filled, 2), gaps=True))
        assert [row[1] for row in kept.rows] == [4, None if filled != "0" else 0, 2]
    with pytest.raises(Rejected, match="거래가 없는 묶음이 없음"):
        settled(city, replace(table, sql=BY_MONTH.format(4, 1, 2), gaps=True))
    # 그렇게 적지 않은 틀에서는 전과 같이 버린다.
    with pytest.raises(Rejected, match="정답에 0이 있음"):
        settled(city, replace(table, sql=BY_MONTH.format(4, 0, 2)))
    with pytest.raises(Rejected, match="빈 값이 있음"):
        settled(city, replace(table, sql=BY_MONTH.format(4, "NULL::int", 2)))


def test_a_template_may_raise_the_row_limit_up_to_what_the_tool_returns(city: City) -> None:
    def series(n: int, **changes: object) -> Draft:
        return replace(ONE, sql=f"SELECT generate_series(1, {n}) AS n", row_count=n, **changes)

    with pytest.raises(Rejected, match="12행을 넘음"):
        settled(city, series(13))
    assert len(settled(city, series(25, max_rows=25)).rows) == 25
    assert len(settled(city, series(50, max_rows=50)).rows) == 50
    with pytest.raises(Rejected, match="25행을 넘음"):
        settled(city, series(26, max_rows=25))
    # 도구는 50행까지만 돌려준다. 그보다 긴 정답은 틀의 잘못이라 버리지 않고 멈춘다.
    with pytest.raises(QuestionSetError, match="행 수 제한"):
        settled(city, series(51, max_rows=51))


def test_rows_in_any_order_are_marked_and_compared_without_order(city: City) -> None:
    pair = "SELECT * FROM (VALUES ('가', 1), ('나', 2)) AS v (name, n) ORDER BY {}"
    draft = replace(ONE, sql=pair.format("1"), columns=(TEXT, INT), row_count=2)
    assert settled(city, draft).row_order is RowOrder.GIVEN
    assert settled(city, replace(draft, traps=[]).trap_sql("순서만 바꿈", pair.format("1 DESC"))).traps
    loose = replace(draft, any_order=True, traps=[])
    kept = settled(city, loose)
    assert kept.row_order is RowOrder.ANY
    assert kept.any_order
    # 순서를 보지 않는 문항에서는 순서만 다른 함정이 정답과 같은 답이다.
    with pytest.raises(Rejected, match=r"함정 SQL의 답이 정답과 같음\(순서만 바꿈\)"):
        settled(city, replace(loose, traps=[]).trap_sql("순서만 바꿈", pair.format("1 DESC")))


# 종류 H: 질문 글을 읽어 다시 센다

Reader = Callable[..., list[Row]]
READERS: dict[str, tuple[re.Pattern[str], Reader]] = {}

SPAN = r"(?P<when>\d{4}년부터 \d{4}년까지|\d{4}년)"
TENTH = r" 소수 첫째 자리까지 반올림해 주세요\."
HUNDREDTH = r" 소수 둘째 자리까지 반올림해 주세요\."
GU_NAMES = sorted(region.sgg_nm for region in SEOUL_GU)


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


def squeeze(name: str) -> str:
    return name.replace(" ", "")


def middle(values: list[Decimal]) -> Decimal:
    ordered = sorted(values)
    half = len(ordered) // 2
    return ordered[half] if len(ordered) % 2 else (ordered[half - 1] + ordered[half]) / 2


def named_nowhere(book: Book, called: str) -> None:
    found = sorted({deal.name for deal in book.every() if called in squeeze(deal.name)})
    assert not found, f"자료에 없어야 하는 이름이 있습니다: {found}"


def nothing_alike(book: Book, gu: str, called: str) -> None:
    alike = {
        name
        for name in {squeeze(deal.name) for deal in book.every(gu=gu)}
        if name in called or any(called[i : i + 3] in name for i in range(len(called) - 2))
    }
    assert not alike, f"이름이 비슷한 단지가 그 구에 있습니다: {sorted(alike)}"


# 이름으로 찾은 단지가 자료에 없다. 정답 SQL처럼 기간과 해제를 가리지 않고 그 이름의 거래를 센다.


@reads("H01", GU, "의 ", APT, " 단지는 ", WHEN, r"에 몇 건 거래됐나요\?")
def _(book: Book, gu: str, apt: str, when: str) -> list[Row]:
    named_nowhere(book, apt)
    nothing_alike(book, gu, apt)
    assert book.live(when, gu), "그해 그 구에 거래가 없습니다"
    return [(sum(apt in squeeze(deal.name) for deal in book.every(gu=gu)),)]


@reads(
    "H02", GU, " ", DONG, " ", APT, r" 아파트의 전용 (?P<size>\d+)㎡는 2020년부터 2025년까지 모두 몇 건 거래됐나요\?"
)
def _(book: Book, gu: str, dong: str, apt: str, size: str) -> list[Row]:
    named_nowhere(book, apt)
    nothing_alike(book, gu, apt)
    same_size = [
        deal for deal in book.live("2020년부터 2025년까지", gu, dong) if int(size) <= deal.area < int(size) + 1
    ]
    assert same_size, "그 동에 그 면적의 거래가 없습니다"
    return [(sum(apt in squeeze(deal.name) for deal in book.every(gu=gu, dong=dong)),)]


@reads("H03", GU, " ", DONG, " ", APT, "에서는 ", WHEN, r"에 아파트 매매가 몇 건 있었나요\?")
def _(book: Book, gu: str, dong: str, apt: str, when: str) -> list[Row]:
    named_nowhere(book, apt)
    base, number, suffix = re.fullmatch(r"(.+?)(\d{1,2})(차|단지)", apt).groups()
    family = {squeeze(deal.name) for deal in book.every(gu=gu, dong=dong) if squeeze(deal.name).startswith(base)}
    assert f"{base}{int(number) - 1}{suffix}" in family, f"번호만 다른 단지가 그 동에 없습니다: {sorted(family)}"
    other = re.compile(re.escape(base) + rf"\(?{number}(\D|$)")
    assert not [deal.name for deal in book.every() if other.match(squeeze(deal.name))], (
        "그 번호가 다르게 적힌 단지가 있습니다"
    )
    longer = {deal.name for deal in book.every(gu=gu) if re.match(re.escape(base) + r"[^\d(]", squeeze(deal.name))}
    assert not longer, f"앞부분 뒤에 다른 말이 붙은 단지가 있습니다: {sorted(longer)}"
    assert book.live(when, gu, dong), "그해 그 동에 거래가 없습니다"
    return [(sum(apt in squeeze(deal.name) for deal in book.every(gu=gu)),)]


# 합계와 비율에서 맞는 거래가 없다


@reads("H04", WHEN, "에 ", GU, " ", DONG, r"에서 거래된 아파트의 거래금액을 모두 더하면 몇 만원인가요\?")
def _(book: Book, when: str, gu: str, dong: str) -> list[Row]:
    assert book.live(when, gu), "그달 그 구에 거래가 없습니다"
    assert not book.live(when, gu, dong), "맞는 거래가 있습니다"
    return [(sum(deal.amount for deal in book.live(when, gu, dong)),)]


def direct_share(book: Book, when: str, gu: str, dong: str) -> list[Row]:
    """분모가 0이면 값을 낼 수 없다. 그때 정답 SQL은 분모가 되는 거래를 센다. 분자만 0이면 0.0이 답이다."""
    deals = book.live(when, gu, dong)
    assert days_of(when)[0] >= days_of("2021년 11월")[0], "거래유형의 값이 없는 기간입니다"
    assert not any(is_direct(deal) for deal in deals), "직거래가 있습니다"
    if "월" in when:
        assert not deals, "맞는 거래가 있습니다"
        assert any(is_direct(deal) for deal in book.live(gu=gu, dong=dong)), "그 동에는 직거래가 한 건도 없습니다"
        return [(len(deals),)]
    assert len(deals) >= 30, "거래가 적습니다"
    return [(percent(sum(is_direct(deal) for deal in deals), len(deals)),)]


SHARE = (WHEN, "에 ", GU, " ", DONG, r"에서 거래된 아파트 가운데 직거래의 비율은 몇 %인가요\?", TENTH)
reads("H05", *SHARE)(direct_share)
reads("H06", *SHARE)(direct_share)


# 질문이 자릿수를 말하지 않은 값


@reads(
    "H07",
    WHEN,
    " ",
    GU,
    " ",
    DONG,
    r" 아파트의 ㎡당 거래금액은 평균 몇 만원인가요\? 거래마다 거래금액을 전용면적으로 나눈 뒤 평균해 주세요\.",
)
def _(book: Book, when: str, gu: str, dong: str) -> list[Row]:
    return [(mean(deal.amount / deal.area for deal in book.live(when, gu, dong)),)]


@reads(
    "H08",
    WHEN,
    " ",
    GU,
    r" 아파트의 평당 거래금액은 평균 몇 만원인가요\? 거래마다 거래금액을 평수로 나눈 뒤 평균해 주세요\.",
)
def _(book: Book, when: str, gu: str) -> list[Row]:
    return [(mean(deal.amount / (deal.area / Decimal("3.3058")) for deal in book.live(when, gu)),)]


@reads("H09", WHEN, "에 ", GU, " ", DONG, r"에서 거래된 아파트의 평균 전용면적은 몇 ㎡이고 평균 층은 몇 층인가요\?")
def _(book: Book, when: str, gu: str, dong: str) -> list[Row]:
    deals = book.live(when, gu, dong)
    return [(mean(deal.area for deal in deals), mean(deal.floor for deal in deals))]


# 소수 자리로 묻는 중앙값


@reads("H10", WHEN, "에 ", GU, " ", DONG, r"에서 거래된 아파트의 전용면적 중앙값은 몇 ㎡인가요\?", HUNDREDTH)
def _(book: Book, when: str, gu: str, dong: str) -> list[Row]:
    return [(middle([deal.area for deal in book.live(when, gu, dong)]),)]


@reads(
    "H11",
    WHEN,
    " ",
    GU,
    r" 아파트의 ㎡당 거래금액의 중앙값은 몇 만원인가요\? 거래마다 거래금액을 전용면적으로 나눈 값의 중앙값을 구하고,",
    TENTH,
)
def _(book: Book, when: str, gu: str) -> list[Row]:
    return [(middle([deal.amount / deal.area for deal in book.live(when, gu)]),)]


@reads("H12", WHEN, "에 ", GU, " ", DONG, r"에서 거래된 아파트의 거래금액 중앙값은 몇 억원인가요\?", HUNDREDTH)
def _(book: Book, when: str, gu: str, dong: str) -> list[Row]:
    return [(middle([Decimal(deal.amount) for deal in book.live(when, gu, dong)]) / 10_000,)]


# 집계한 순위에서 값이 같다


def top(values: dict[tuple[str, ...], int], n: int) -> list[Row]:
    """값이 큰 순서로 n개. 값이 같으면 이름의 오름차순으로 가른다. 그 규칙에 따라 표가 달라지는 값이어야 한다."""
    by_name = sorted(values.items(), key=lambda pair: (-pair[1], pair[0]))[:n]
    by_name_backwards = sorted(
        sorted(values.items(), key=lambda pair: pair[0], reverse=True), key=lambda pair: -pair[1]
    )[:n]
    assert by_name != by_name_backwards, "값이 같은 것을 어느 순서로 갈라도 같은 표입니다"
    return [(key[0], value) for key, value in by_name]


@reads(
    "H13",
    WHEN,
    "에 ",
    GU,
    r"에서 아파트 매매가 가장 많았던 법정동 (?P<n>\d)곳을 많은 순서로 알려 주세요\. 동 이름과 건수를 적어 주세요\.",
)
def _(book: Book, when: str, gu: str, n: str) -> list[Row]:
    return top(Counter((deal.dong,) for deal in book.live(when, gu)), int(n))


@reads(
    "H14",
    WHEN,
    "에 ",
    GU,
    " ",
    DONG,
    r"에서 가장 많이 거래된 아파트 단지 (?P<n>\d)곳을 많은 순서로 알려 주세요\. 단지명과 건수를 적어 주세요\.",
)
def _(book: Book, when: str, gu: str, dong: str, n: str) -> list[Row]:
    return top(Counter((deal.name, deal.seq) for deal in book.live(when, gu, dong)), int(n))


@reads(
    "H15",
    WHEN,
    "에 ",
    GU,
    r"에서 거래된 아파트 단지마다 최고 거래금액을 구해 높은 순서로 (?P<n>\d)곳을 알려 주세요\. ",
    r"단지명과 최고 거래금액\(만원\)을 적어 주세요\.",
)
def _(book: Book, when: str, gu: str, n: str) -> list[Row]:
    highest: dict[tuple[str, ...], int] = {}
    for deal in book.live(when, gu):
        highest[deal.name, deal.seq] = max(deal.amount, highest.get((deal.name, deal.seq), 0))
    return top(highest, int(n))


# 거래가 없는 묶음


@reads("H16", WHEN, " ", GU, " ", DONG, r"의 아파트 매매 건수를 월별로 알려 주세요\. 1월부터 순서대로 적어 주세요\.")
def _(book: Book, when: str, gu: str, dong: str) -> list[Row]:
    year = days_of(when)[0].year
    rows = [(f"{year}{month:02d}", len(book.live(f"{year}년 {month}월", gu, dong))) for month in range(1, 13)]
    assert any(n == 0 for _, n in rows), "거래가 없는 달이 없습니다"
    assert sum(n for _, n in rows) >= 12, "거래가 적습니다"
    return rows


@reads(
    "H17",
    GU,
    " ",
    DONG,
    " ",
    APT,
    " 단지의 ",
    WHEN,
    r" 평균 거래금액을 분기별로 알려 주세요\. 1분기부터 순서대로 적어 주세요\. 단위는 만원이고 정수로 반올림해 주세요\.",
)
def _(book: Book, gu: str, dong: str, apt: str, when: str) -> list[Row]:
    rows = []
    for quarter in (1, 2, 3, 4):
        deals = book.of_complex(gu, dong, apt, f"{when} {quarter}분기")
        rows.append((quarter, mean(deal.amount for deal in deals) if deals else None))
    assert any(value is None for _, value in rows), "거래가 없는 분기가 없습니다"
    return rows


@reads(
    "H18",
    WHEN,
    r"에 (?P<low>\d+)억원 이상에 거래된 아파트 매매 건수를 구별로 알려 주세요\. 구 이름의 가나다순으로 적어 주세요\.",
)
def _(book: Book, when: str, low: str) -> list[Row]:
    rows = [(gu, sum(deal.amount >= int(low) * 10_000 for deal in book.live(when, gu))) for gu in GU_NAMES]
    assert sum(n == 0 for _, n in rows) >= 1, "거래가 없는 구가 없습니다"
    assert sum(n > 0 for _, n in rows) >= 3, "거래가 있는 구가 적습니다"
    return rows


# 50행을 넘는 표. 물은 순서의 앞 50행이 정답이다


def first_fifty(rows: list[Row]) -> list[Row]:
    assert len(rows) > 50, f"표가 {len(rows)}행이라 자를 것이 없습니다"
    assert all(row[-1] > 0 for row in rows), "거래가 없는 묶음이 끼어 있습니다"
    return rows[:50]


@reads(
    "H19",
    GU,
    r"의 아파트 매매 건수를 (?P<first>\d{4})년 1월부터 2026년 10월까지 월별로 알려 주세요\. ",
    r"이른 달부터 순서대로 적어 주세요\.",
)
def _(book: Book, gu: str, first: str) -> list[Row]:
    months = [
        (year, month) for year in range(int(first), 2027) for month in range(1, 13) if (year, month) <= (2026, 10)
    ]
    return first_fifty([(f"{year}{month:02d}", len(book.live(f"{year}년 {month}월", gu))) for year, month in months])


@reads(
    "H20",
    WHEN,
    r" 서울의 아파트 매매 건수를 법정동별로 알려 주세요\. 구 이름의 가나다순으로, 같은 구 안에서는 동 이름의 ",
    r"가나다순으로 한 행씩 적어 주세요\. 구 이름과 동 이름과 건수를 적어 주세요\.",
)
def _(book: Book, when: str) -> list[Row]:
    counts = Counter((deal.gu, deal.dong) for deal in book.live(when))
    return first_fifty([(gu, dong, n) for (gu, dong), n in sorted(counts.items())])


@reads(
    "H21",
    r"전용면적 (?P<size>\d+)㎡ 이하 아파트의 매매 건수를 ",
    SPAN,
    r" 구별, 연도별로 알려 주세요\. 구 이름의 가나다순으로, ",
    r"같은 구 안에서는 연도순으로 한 행씩 적어 주세요\. 구 이름과 연도와 건수를 적어 주세요\.",
)
def _(book: Book, size: str, when: str) -> list[Row]:
    first, last = (day.year for day in days_of(when))
    rows = [
        (gu, year, sum(deal.area <= int(size) for deal in book.live(f"{year}년", gu)))
        for gu in GU_NAMES
        for year in range(first, last + 1)
    ]
    return first_fifty(rows)


# 두 구에 걸친 단지 번호


def across_two_gus(book: Book, dong: str, called: str, when: str) -> dict[str, list[Deal]]:
    """동과 이름으로 찾은 단지의 거래를 구마다 나눈 것. 두 구에 모두 그 기간의 거래가 있어야 한다."""
    found = {deal.seq for deal in book.every(dong=dong) if called in deal.name}
    assert len(found) == 1, f"{dong}에서 '{called}'(이)라는 이름으로 찾은 단지가 {len(found)}곳입니다"
    by_gu: dict[str, list[Deal]] = {}
    for deal in book.every():
        if deal.seq in found:
            by_gu.setdefault(deal.gu, [])
    assert len(by_gu) == 2, f"단지 번호가 {len(by_gu)}개 구에 있습니다"
    for deal in book.live(when):
        if deal.seq in found:
            by_gu[deal.gu].append(deal)
    assert all(by_gu.values()), "그 기간에 거래가 없는 구가 있습니다"
    return by_gu


@reads("H22", DONG, "의 ", APT, " 단지는 ", SPAN, r"에? 모두 몇 건 거래됐나요\?")
def _(book: Book, dong: str, apt: str, when: str) -> list[Row]:
    return [(sum(len(deals) for deals in across_two_gus(book, dong, apt, when).values()),)]


@reads("H23", SPAN, r"에? ", DONG, " ", APT, r" 단지에서 거래된 아파트의 거래금액을 모두 더하면 몇 만원인가요\?")
def _(book: Book, when: str, dong: str, apt: str) -> list[Row]:
    return [(sum(deal.amount for part in across_two_gus(book, dong, apt, when).values() for deal in part),)]


@reads("H24", DONG, " ", APT, " 단지의 ", SPAN, r" 평균 거래금액은 몇 만원인가요\? 정수로 반올림해 주세요\.")
def _(book: Book, dong: str, apt: str, when: str) -> list[Row]:
    deals = [deal for part in across_two_gus(book, dong, apt, when).values() for deal in part]
    return [(mean(deal.amount for deal in deals),)]


def test_every_template_of_this_kind_has_a_reader() -> None:
    assert len(H) == 24
    assert sorted(READERS) == sorted(H)


def test_answers_match_a_recount_without_sql(city: City) -> None:
    assert [line for question in city.questions.values() for line in differences(question, city.book)] == []


def test_recount_notices_a_wrong_answer(city: City) -> None:
    # 위의 시험이 언제나 통과하는 것이 아닌지 본다. 정답의 마지막 행에서 채점하는 값 하나를 바꾼다.
    for question in city.questions.values():
        *head, last = question.rows
        index = max(i for i, column in enumerate(question.columns) if column.kind is not Kind.LABEL)
        value = last[index]
        changed = 1 if value is None else f"{value}x" if isinstance(value, str) else value + 1
        wrong = replace(question, rows=(*head, (*last[:index], changed, *last[index + 1 :])))
        assert len(differences(wrong, city.book)) == 1, question.id


def test_other_seeds_also_match_the_recount(city: City) -> None:
    # 한 번 뽑은 값에서만 맞는 SQL이 아닌지 본다. 조건의 경계에 걸린 거래(딱 30억원, 딱 60㎡)가 든 값도 나와야 한다.
    on_the_line = Counter()
    for n in range(6):
        for template_id, template in H.items():
            question = draw_question(template, f"다른 seed {n}", city.pool, city.tool).question
            assert differences(question, city.book) == [], (template_id, n)
            found = READERS[template_id][0].fullmatch(question.question)
            if template_id == "H18":
                on_the_line[template_id] += any(
                    deal.amount == int(found["low"]) * 10_000 for deal in city.book.live(found["when"])
                )
            if template_id == "H21":
                on_the_line[template_id] += any(
                    deal.area == int(found["size"]) for deal in city.book.live(found["when"])
                )
    assert all(on_the_line[template_id] >= 1 for template_id in ("H18", "H21")), on_the_line


def test_recount_notices_a_value_where_the_situation_does_not_happen(city: City) -> None:
    # 다시 세는 함수는 답만 보지 않는다. 틀이 보려는 상황이 벌어지지 않는 값이면 알린다.
    book, questions = city.book, city.questions
    busiest = Counter(deal.gu for deal in city.deals).most_common(1)[0][0]
    busy_dong = Counter(deal.dong for deal in book.live("2024년", busiest)).most_common(1)[0][0]

    def complaint(template_id: str, text: str) -> str:
        return differences(replace(questions[template_id], question=text), book)[0]

    assert "맞는 거래가 있습니다" in complaint(
        "H04", f"2024년 5월에 {busiest} {busy_dong}에서 거래된 아파트의 거래금액을 모두 더하면 몇 만원인가요?"
    )
    assert "거래가 없는 달이 없습니다" in complaint(
        "H16", f"2024년 {busiest} {busy_dong}의 아파트 매매 건수를 월별로 알려 주세요. 1월부터 순서대로 적어 주세요."
    )
    assert "자를 것이 없습니다" in complaint(
        "H19",
        f"{busiest}의 아파트 매매 건수를 2023년 1월부터 2026년 10월까지 월별로 알려 주세요. 이른 달부터 순서대로 적어 주세요.",
    )
    assert "자료에 없어야 하는 이름" in complaint("H01", "강남구의 '은마' 단지는 2024년에 몇 건 거래됐나요?")
    assert "찾은 단지가 0곳" in complaint("H22", "걸친동의 '없는마을' 단지는 2024년에 모두 몇 건 거래됐나요?")
    one_gu = next(deal for deal in city.deals if deal.gu == busiest and deal.dong == busy_dong and "(" not in deal.name)
    assert "단지 번호가 1개 구에" in complaint(
        "H22", f"{busy_dong}의 '{one_gu.name}' 단지는 2024년에 모두 몇 건 거래됐나요?"
    )


@pytest.mark.parametrize("template_id", ["H01", "H02"])
def test_a_made_up_name_is_not_asked_where_a_real_one_is_alike(
    city: City, monkeypatch: pytest.MonkeyPatch, template_id: str
) -> None:
    # 비슷한 이름의 단지가 그 구에 있으면 그 단지의 이름을 잘못 적은 질문으로 읽을 수 있다.
    def names_of(attempt: int) -> set[str]:
        return {deal.name for deal in city.book.every(gu=Draw(city.pool, SEED, template_id, attempt).gu())}

    attempt = next(n for n in range(50) if any(len(name) == 2 for name in names_of(n)))
    short = min(name for name in names_of(attempt) if len(name) == 2)
    longer = min(name for name in names_of(attempt) if re.fullmatch(r"\w{4,}", name))
    for made_up in (f"{short}빛채", f"{longer[:3]}빛"):
        monkeypatch.setattr(h_unsettled, "MADE_UP_NAMES", (made_up,))
        draft = H[template_id].fill(Draw(city.pool, SEED, template_id, attempt))
        with pytest.raises(Rejected, match="이름이 비슷한 단지가 없음"):
            settle(H[template_id], draft, city.pool, city.tool)
        # 다시 세는 쪽도 같은 것을 알린다.
        question = replace(city.questions[template_id], question=draft.question)
        assert "이름이 비슷한 단지가 그 구에 있습니다" in differences(question, city.book)[0]


@pytest.mark.parametrize("template_id", ["H01", "H02"])
def test_a_made_up_name_is_not_asked_when_another_gu_has_it(
    city: City, monkeypatch: pytest.MonkeyPatch, template_id: str
) -> None:
    # 브랜드로 지은 이름은 묻는 구에 없어도 다른 구에 있을 수 있다. 그러면 자료에 없는 단지라고 하기 어렵다.
    gu = Draw(city.pool, SEED, template_id, 0).gu()
    here = {squeeze(deal.name) for deal in city.book.every(gu=gu)}
    elsewhere = min({squeeze(deal.name) for deal in city.deals} - here)
    monkeypatch.setattr(h_unsettled, "MADE_UP_NAMES", (elsewhere,))
    draft = H[template_id].fill(Draw(city.pool, SEED, template_id, 0))
    assert draft.question.startswith(gu) and f"'{elsewhere}'" in draft.question
    with pytest.raises(Rejected, match="서울 어디에도 그 이름의 단지가 없음"):
        settle(H[template_id], draft, city.pool, city.tool)
    # 다시 세는 쪽도 같은 것을 알린다.
    question = replace(city.questions[template_id], question=draft.question)
    assert "자료에 없어야 하는 이름" in differences(question, city.book)[0]


def test_a_number_is_not_asked_where_a_longer_name_may_be_that_apartment(city: City) -> None:
    # 3차로 분양한 단지가 '○○센트럴'로 이름을 바꿨거나 '○○아파트3차'로 적혀 있으면, 3차는 자료에 있는 단지다.
    # 그 구에 있는 이름의 앞 세 글자에 '1차'를 붙인 단지가 하나 더 있는 것처럼 꾸민다.
    gu = Draw(city.pool, SEED, "H03", 0).gu()
    deal = next(deal for deal in city.book.every(gu=gu) if re.fullmatch(r"\w{4,}", deal.name))
    base = deal.name[:3]
    draw = Draw(SimpleNamespace(rows=lambda _: [(deal.dong, f"{base}1차")]), SEED, "H03", 0)
    draft = H["H03"].fill(draw)
    assert f"{gu} {deal.dong} '{base}2차'" in draft.question
    with pytest.raises(Rejected, match="앞부분 뒤에 다른 말이 붙은 단지가 없음"):
        settle(H["H03"], draft, city.pool, city.tool)
    # 다시 세는 쪽도 같은 것을 알린다.
    book = Book([*city.deals, deal._replace(name=f"{base}1차")])
    question = replace(city.questions["H03"], question=draft.question)
    assert "앞부분 뒤에 다른 말이 붙은 단지가 있습니다" in differences(question, book)[0]


def test_an_apartment_in_two_gus_is_asked_only_where_both_have_trades(
    city: City, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 그 기간의 거래가 한 구에만 적혀 있으면 구를 가르는지에 따라 답이 달라지지 않는다. 거래가 한 구에만 있는 날을 넣어 본다.
    gus: dict[date, set[str]] = {}
    for deal in city.book.live(dong="걸친동"):
        gus.setdefault(deal.day, set()).add(deal.gu)
    for gu in ("강남구", "서초구"):
        day = min(day for day, found in gus.items() if found == {gu})
        one_day = Period(f"{day}", day, day + timedelta(days=1))
        monkeypatch.setattr(h_unsettled, "some_period", lambda _, p=one_day: p)
        for template_id in ("H22", "H23", "H24"):
            draft = H[template_id].fill(Draw(city.pool, SEED, template_id, 0))
            with pytest.raises(Rejected, match="구에 적힌 거래"):
                settle(H[template_id], draft, city.pool, city.tool)


# 종류 H: 틀의 성질

NO_MATCH = {"H01", "H02", "H03", "H05"}
RULES = {
    **dict.fromkeys(("H01", "H02", "H03"), (NO_SUCH_APT,)),
    **dict.fromkeys(("H04", "H05", "H06"), (LIVE_ONLY, ZERO_TOTAL)),
    **dict.fromkeys(("H07", "H09"), (LIVE_ONLY, UNSAID_DIGITS)),
    "H08": (LIVE_ONLY, PYEONG, UNSAID_DIGITS),
    **dict.fromkeys(("H10", "H11", "H12"), (LIVE_ONLY, MEDIAN_DIGITS)),
    **dict.fromkeys(("H13", "H14", "H15"), (LIVE_ONLY, TIES)),
    **dict.fromkeys(("H16", "H18"), (LIVE_ONLY, EMPTY_GROUPS)),
    "H17": (LIVE_ONLY, FIND_APT, EMPTY_GROUPS),
    **dict.fromkeys(("H19", "H20", "H21"), (LIVE_ONLY, OVER_FIFTY)),
    **dict.fromkeys(("H22", "H23", "H24"), (LIVE_ONLY, FIND_APT, TWO_GU_APT)),
}
TRAPS = {"H04": 1, "H07": 2, "H08": 3, "H09": 1, "H10": 1, "H11": 2, "H12": 1, **{f"H{n}": 1 for n in range(13, 25)}}


def test_status_rules_and_traps_of_the_templates(city: City) -> None:
    for template_id, question in city.questions.items():
        assert question.id == template_id
        assert question.category == "프롬프트가 정하지 않은 곳"
        assert question.status is (Status.NO_MATCH if template_id in NO_MATCH else Status.ANSWERED), template_id
        assert question.rules == RULES[template_id], template_id
        assert all(rule in RULE_MEANINGS for rule in question.rules)
        assert len(question.traps) == TRAPS.get(template_id, 0), template_id
        assert len({trap.mistake for trap in question.traps}) == len(question.traps)
        assert question.row_order is RowOrder.GIVEN
    # 세 틀이 한 상황이고, 한 상황의 틀은 같은 정답 규칙을 적는다.
    for first in range(1, 25, 3):
        situation = [set(RULES[f"H{n:02d}"]) for n in range(first, first + 3)]
        assert len(set.intersection(*situation) - {LIVE_ONLY, FIND_APT}) == 1, first


def test_zero_and_missing_values_are_only_where_a_rule_puts_them(city: City) -> None:
    for template_id, question in city.questions.items():
        numbers = [value for row in question.rows for value in row if not isinstance(value, str)]
        rule = set(question.rules) & {NO_SUCH_APT, ZERO_TOTAL, EMPTY_GROUPS}
        assert bool(rule) == any(value is None or value == 0 for value in numbers), template_id
        if rule and EMPTY_GROUPS not in rule:
            assert question.rows == ((0,),), template_id
    assert city.questions["H04"].columns[0].kind is Kind.INT
    assert (city.questions["H06"].columns[0].kind, city.questions["H06"].columns[0].digits) == (Kind.REAL, 1)
    assert any(None in row for row in city.questions["H17"].rows)


def test_questions_do_not_say_what_the_rule_decides(city: City) -> None:
    # 정답 규칙이 정하는 것을 질문이 말해 주면 그 상황을 재는 문항이 아니다.
    said = {
        NO_SUCH_APT: r"없|찾",
        ZERO_TOTAL: r"없|0건|0원|0으로|0\.0",
        UNSAID_DIGITS: r"반올림|자리|정수|소수",
        MEDIAN_DIGITS: r"numeric|형|올림한|버림",
        TIES: r"같으면|같은|동률|가나다|이름순|오름차순",
        EMPTY_GROUPS: r"없는|없어도|0건|빈 |모든|달마다|분기마다|한 행씩|25개",
        OVER_FIFTY: r"50행|50개|앞의|자르|잘라|전체 행",
        TWO_GU_APT: r"두 구|걸쳐|모든 구|구를 가리지",
    }
    for template_id, question in city.questions.items():
        for rule in set(question.rules) & set(said):
            assert not re.search(said[rule], question.question), (template_id, rule)
    # 둘째 구로 적힌 행은 구 코드만 다른 것이라, 구를 말하면 규칙대로 센 값이 그 단지의 거래와 달라진다.
    assert not [i for i in ("H22", "H23", "H24") if re.search(r"[가-힣]구 ", city.questions[i].question)]


def test_digits_of_the_columns_follow_the_question_or_the_rule(city: City) -> None:
    for template_id, question in city.questions.items():
        text = question.question
        digits = [column.digits for column in question.columns if column.kind is Kind.REAL]
        if UNSAID_DIGITS in question.rules:
            assert digits == ([1, 1] if template_id == "H09" else [0]), template_id
        elif digits:
            said = {"정수로 반올림": 0, "소수 첫째 자리까지 반올림": 1, "소수 둘째 자리까지 반올림": 2}
            assert digits == [value for words, value in said.items() if words in text], template_id


def test_sql_has_nothing_that_changes_between_databases(city: City) -> None:
    for template_id, question in city.questions.items():
        for sql in (question.sql, *(trap.sql for trap in question.traps)):
            assert sql is not None
            assert "trade_id" not in sql, template_id
            assert "interval" not in sql.lower(), template_id
            if len(question.rows) > 1:
                assert "ORDER BY" in sql, template_id


def test_tables_over_fifty_rows_are_cut_by_the_sql(city: City) -> None:
    for template_id in ("H19", "H20", "H21"):
        question = city.questions[template_id]
        assert question.sql.endswith("\nLIMIT 50")
        assert len(question.rows) == 50
        whole = city.pool.number(f"SELECT count(*) FROM (\n{question.sql.removesuffix('LIMIT 50')}\n) AS whole")
        assert whole > 50, template_id


def test_made_up_names_are_not_in_the_city(city: City) -> None:
    names = {squeeze(deal.name) for deal in city.deals}
    assert len(set(MADE_UP_NAMES)) == len(MADE_UP_NAMES) >= 10
    assert not [made_up for made_up in MADE_UP_NAMES if any(made_up in name for name in names)]


def test_a_median_on_a_rounding_boundary_takes_both_neighbours(city: City) -> None:
    # 두 값의 한가운데는 반올림의 경계다. 모델이 numeric으로 바꿔 반올림한 값(올림)도, 내린 값도 맞아야 한다.
    column = Column("중앙값", *real(2))
    for low, high, down, up in (
        ("59.48", "59.97", 59.72, 59.73),
        ("84.92", "84.93", 84.92, 84.93),
        ("84.96", "33.19", 59.07, 59.08),
    ):
        pair = f"FROM (VALUES ({low}::numeric), ({high})) AS v (x)"
        gold = city.tool.run(f"SELECT {median_of('x')} AS m {pair}").rows[0][0]
        rounded = city.tool.run(f"SELECT round({median_of('x')}, 2) AS m {pair}").rows[0][0]
        assert rounded == up
        assert [same_value(column, gold, answer) for answer in (down, up)] == [True, True], (low, high)
        # numeric으로 바꾸지 않은 값은 double precision의 끝자리 오차 때문에 한쪽만 받는다.
        raw = city.tool.run(f"SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY x) AS m {pair}").rows[0][0]
        assert [same_value(column, raw, answer) for answer in (down, up)] != [True, True], (low, high)


# 만든 기록과 검수 글


def test_records_and_files_are_split_into_dev_and_test(city: City, tmp_path: Path) -> None:
    drawn = list(city.drawn.values())
    now = datetime(2026, 12, 26, 3, 0, tzinfo=UTC)
    records = build_records(city.db.agent, "시험용 seed", drawn, now=now, version="v0.3")
    dev = dev_ids("시험용 seed", "v0.3") & set(H)
    assert set(records) == {"dev", "test"}
    assert set(records["dev"]["draws"]) == dev
    assert set(records["test"]["draws"]) == set(H) - dev
    assert (records["dev"]["questions"], records["test"]["questions"]) == (8, 16)
    for split, record in records.items():
        assert (record["set"], record["split"], record["seed"]) == ("v0.3", split, "시험용 seed")
        assert record["made_at"] == "2026-12-26T12:00:00+09:00"
        mine = [item for item in drawn if item.question.id in record["draws"]]
        assert record["traps"] == sum(len(item.question.traps) for item in mine)
        assert record["rejected"] == sum(item.rejected.total() for item in mine)
    # 버린 사유에는 틀이 찾는 값이 드러난다. dev의 기록에 시험 문항의 것이 없어야 한다.
    assert not set(records["dev"]["draws"]) & set(records["test"]["draws"])

    folder = tmp_path / "v0.3"
    write_set(folder, drawn, records)
    assert sorted(path.name for path in folder.iterdir()) == [
        "build_dev.json",
        "build_test.json",
        "dev.jsonl",
        "test.jsonl",
    ]
    for split in ("dev", "test"):
        loaded = load_questions(questions_path(folder, split))
        assert {question.id for question in loaded} == set(records[split]["draws"])
        assert loaded == [item.question for item in drawn if item.question.id in records[split]["draws"]]
        assert json.loads(record_path(folder, split).read_text("utf-8")) == records[split]
    with pytest.raises(QuestionSetError, match="이미 있습니다"):
        write_set(folder, drawn, records)


def test_review_shows_the_rules_and_the_missing_values(city: City) -> None:
    questions = [city.questions[i] for i in ("H04", "H13", "H17", "H19")]
    text = build_review("dev", questions, city.tool, now=datetime(2026, 12, 26, 3, 0, tzinfo=UTC), version="v0.3")
    assert text.startswith("# 검수: v0.3 dev 4문항\n")
    assert "`questions/v0.3/dev.jsonl`" in text
    assert "## H. 프롬프트가 정하지 않은 곳" in text
    for rule in (ZERO_TOTAL, TIES, EMPTY_GROUPS, OVER_FIFTY):
        assert f"- {rule}: {RULE_MEANINGS[rule]}" in text
    assert "질문에 적지 않은 규칙: 해제 제외, 거래 없는 묶음" not in text  # 단지 찾기가 사이에 든다
    assert "질문에 적지 않은 규칙: 해제 제외, 단지 찾기, 거래 없는 묶음" in text
    assert "(빈 값)" in text
    assert "채점은 행의 순서를 보지 않는다" not in text
    loose = replace(city.questions["H13"], row_order=RowOrder.ANY, rows=city.questions["H13"].rows[:3])
    assert "채점은 행의 순서를 보지 않는다" in build_review(
        "dev", [loose], city.tool, now=datetime(2026, 12, 26, tzinfo=UTC)
    )
