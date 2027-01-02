"""질문 세트에서 DB 없이 볼 수 있는 것: 표 비교 규칙, 문항 파일, 기간, dev와 시험의 나누기, 굳힌 파일의 모양."""

from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import ClassVar

import pytest
import recount
from fakes import items_for, make_page

from real_estate_qa_agent.answer import Status
from real_estate_qa_agent.cache import UnitKey
from real_estate_qa_agent.errors import QuestionSetError
from real_estate_qa_agent.parse import item_to_trade, parse_envelope
from real_estate_qa_agent.prompt import load_prompt
from real_estate_qa_agent.questions import SEEDS, SPLITS, questions_dir, questions_path, record_path
from real_estate_qa_agent.questions.build import MAX_ROWS, dev_ids, tied, write_set
from real_estate_qa_agent.questions.compare import same_table, same_value
from real_estate_qa_agent.questions.draft import CATEGORIES, PYEONG, RULE_MEANINGS, WHOLE_AREA, template
from real_estate_qa_agent.questions.draw import (
    Draw,
    Period,
    Pool,
    Rejected,
    half,
    month,
    quarter,
    squeeze,
    year,
    years,
)
from real_estate_qa_agent.questions.review import answer_table, short_answer, shown
from real_estate_qa_agent.questions.spec import (
    Column,
    Kind,
    Question,
    Trap,
    dump_questions,
    load_questions,
)
from real_estate_qa_agent.questions.templates import templates_of

# 이 파일은 v0.2 세트(틀 84개)를 본다. v0.3 세트의 테스트는 test_questions_v03.py에 있다.
SEED = SEEDS["v0.2"]
TEMPLATES = templates_of("v0.2")

INT = Column("건수", Kind.INT)
WON = Column("평균(만원)", Kind.REAL, 0)
RATIO = Column("비율(%)", Kind.REAL, 1)
NAME = Column("구", Kind.TEXT)
MONTH = Column("계약월", Kind.LABEL)

EXAMPLE = Question(
    id="A01",
    category=CATEGORIES["A"],
    aim="시험용",
    question="가상구에서 2024년에 '가상' 단지는 몇 건인가요?",
    status=Status.ANSWERED,
    sql='SELECT 1.25 AS "비율(%)", \'가상구\' AS "구"\nFROM apt_trade_not_cancelled AS t',
    columns=(RATIO, NAME),
    rows=((1.25, "가상구"),),
    rules=("해제 제외",),
    traps=(Trap("해제된 거래를 넣음", "SELECT 2"),),
    same_with_cancelled=False,
)


# 표 비교 규칙(결정 7)


@pytest.mark.parametrize(
    ("column", "gold", "value", "same"),
    [
        (INT, 12, 12, True),
        (INT, 12, 12.0, True),
        (INT, 12, 13, False),
        (INT, 12, 12.4, False),
        (INT, 12, "12", False),
        (INT, 12, None, False),
        (INT, 1, True, False),
        # 소수 첫째 자리: 12.25를 12.2로 적은 것도 12.3으로 적은 것도 맞다.
        (RATIO, 12.25, 12.2, True),
        (RATIO, 12.25, 12.3, True),
        (RATIO, 12.25, 12.25, True),
        (RATIO, 12.25, 12.19, False),
        (RATIO, 12.25, 12.31, False),
        (RATIO, 12.25, 12, False),
        (RATIO, -41.24, -41.2, True),
        (RATIO, -41.24, 41.2, False),
        (RATIO, 12.25, "12.3", False),
        (WON, 2.5, 2, True),
        (WON, 2.5, 3, True),
        (WON, 2.5, 1, False),
        (WON, 142405.4, 142405, True),
        (WON, 142405.4, 142406, False),
        (NAME, "강남구", " 강남구 ", True),
        (NAME, "강남구", "강남", False),
        (NAME, "202112", 202112, True),
        (NAME, "202112", 202111, False),
    ],
)
def test_same_value(column: Column, gold: object, value: object, same: bool) -> None:
    assert same_value(column, gold, value) is same


def test_same_table_ignores_column_names_order_and_extra_columns() -> None:
    columns, gold = (NAME, INT), (("송파구", 10), ("노원구", 7))
    assert same_table(columns, gold, [("송파구", 10), ("노원구", 7)])
    assert same_table(columns, gold, [(10, 99.5, "송파구"), (7, 98.5, "노원구")])


def test_same_table_needs_every_column_and_row_in_order() -> None:
    columns, gold = (NAME, INT), (("송파구", 10), ("노원구", 7))
    assert not same_table(columns, gold, [("노원구", 7), ("송파구", 10)])  # 행 순서
    assert not same_table(columns, gold, [("송파구",), ("노원구",)])  # 열이 빠짐
    assert not same_table(columns, gold, [("송파구", 10)])  # 행이 빠짐
    assert not same_table(columns, gold, [("송파구", 10), ("노원구", 7), ("강남구", 5)])  # 행이 남음
    assert not same_table(columns, gold, [])
    # 값이 두 열에 나뉘어 있으면 한 열이 아니다.
    assert not same_table((INT,), ((10,), (7,)), [(10, 0), (0, 7)])


def test_same_table_does_not_grade_labels() -> None:
    columns, gold = (MONTH, INT), (("202401", 10), ("202402", 7))
    assert same_table(columns, gold, [("1월", 10), ("2월", 7)])
    assert same_table(columns, gold, [(10,), (7,)])
    assert not same_table(columns, gold, [("202402", 7), ("202401", 10)])


@pytest.mark.parametrize(
    ("column", "a", "b", "same"),
    [
        (INT, 10, 10, True),
        (INT, 10, 9, False),
        (RATIO, 10.04, 9.96, True),  # 둘 다 10.0으로 적힌다
        (RATIO, 10.04, 9.94, False),
        (WON, 2.5, 3.4, True),  # 2.5를 올리면 3
        (WON, 2.5, 1.6, True),  # 2.5를 짝수 쪽으로 붙이면 2
        (WON, 2.6, 2.4, False),
    ],
)
def test_tied_at_the_digits_of_the_question(column: Column, a: float, b: float, same: bool) -> None:
    assert tied(column, a, b) is same


# 문항 파일


def test_question_survives_the_file(tmp_path: Path) -> None:
    no_sql = replace(
        EXAMPLE, id="F01", status=Status.OUT_OF_SCOPE, sql=None, columns=(), rows=(), traps=(), same_with_cancelled=None
    )
    odd = replace(EXAMPLE, question="줄을 나누는 글자(\n, \u2028, \x85)가 든 글")
    path = tmp_path / "dev.jsonl"
    dump_questions(path, [EXAMPLE, no_sql, odd])
    assert load_questions(path) == [EXAMPLE, no_sql, odd]
    data = path.read_bytes()
    assert data.count(b"\n") == 3 and b"\r" not in data
    assert "가상구" in data.decode("utf-8")  # 한글을 그대로 적는다
    assert json.loads(data.splitlines()[0])["columns"][0] == {"name": "비율(%)", "kind": "real", "digits": 1}


def test_broken_file_names_the_line(tmp_path: Path) -> None:
    path = tmp_path / "dev.jsonl"
    with pytest.raises(QuestionSetError, match="문항 파일이 없습니다"):
        load_questions(path)
    path.write_text(EXAMPLE.to_json() + "\n" + '{"id": "A02"}\n', encoding="utf-8")
    with pytest.raises(QuestionSetError, match="2번째 줄"):
        load_questions(path)


def test_digits_belong_to_real_columns_only() -> None:
    with pytest.raises(ValueError, match="자릿수"):
        Column("건수", Kind.INT, 1)
    with pytest.raises(ValueError, match="자릿수"):
        Column("비율", Kind.REAL)


@pytest.mark.parametrize("template_id", ["A01", "Z01"])
def test_template_number_is_new_and_in_a_category(template_id: str) -> None:
    with pytest.raises(ValueError, match="번호가 겹치거나 범주가 없습니다"):
        template(template_id, "시험용")(lambda _: None)
    assert len(TEMPLATES) == 84


NO_QUESTIONS = {split: {"draws": {}, "버린 까닭": "정답에 0이 있다"} for split in SPLITS}


@pytest.mark.parametrize("existing", ["dev.jsonl", "test.jsonl", "build_dev.json", "build_test.json"])
def test_write_set_never_overwrites(tmp_path: Path, existing: str) -> None:
    (tmp_path / existing).write_text("먼저 있던 것", encoding="utf-8")
    with pytest.raises(QuestionSetError, match="이미 있습니다"):
        write_set(tmp_path, [], NO_QUESTIONS)
    assert [path.name for path in tmp_path.iterdir()] == [existing]
    assert (tmp_path / existing).read_text(encoding="utf-8") == "먼저 있던 것"


def test_write_set_makes_the_folder(tmp_path: Path) -> None:
    folder = tmp_path / "questions" / "v0.3"
    write_set(folder, [], NO_QUESTIONS)
    assert {path.name for path in folder.iterdir()} == {"dev.jsonl", "test.jsonl", "build_dev.json", "build_test.json"}
    assert {record_path(folder, split).name for split in SPLITS} == {"build_dev.json", "build_test.json"}
    # 사람도 읽는 파일이라 한글을 \uXXXX로 바꾸지 않는다.
    assert '"버린 까닭": "정답에 0이 있다"' in record_path(folder, "dev").read_text(encoding="utf-8")


# 검수 파일


@pytest.mark.parametrize(
    ("column", "value", "text"),
    [
        (RATIO, 1234.25, "1,234.3"),  # 질문이 정한 자릿수까지 적고, 딱 가운데면 올린다
        (RATIO, 7, "7.0"),
        (WON, 98765.5, "98,766"),
        (INT, 12345, "12,345"),
        (Column("건축년도", Kind.INT), 2004, "2004"),
        (Column("월", Kind.INT), 7, "7"),
        (NAME, "가상구", "가상구"),
        (INT, None, "(빈 값)"),
    ],
)
def test_review_shows_a_value(column: Column, value: object, text: str) -> None:
    assert shown(column, value) == text


def test_review_explains_the_rules_as_the_prompt_does() -> None:
    # 뜻풀이의 수가 프롬프트와 다르면 검수하는 사람이 틀린 기준으로 보게 된다.
    prompt = load_prompt().body
    low, high = re.search(r"(\d+) 이상 (\d+) 미만", RULE_MEANINGS[WHOLE_AREA]).groups()
    assert f"exclu_use_ar >= {low} AND exclu_use_ar < {high}" in prompt
    (pyeong,) = re.findall(r"전용면적을 [\d.]+로 나눈 값으로 읽", RULE_MEANINGS[PYEONG])
    assert pyeong in prompt


def test_review_sums_up_the_answer_in_one_line() -> None:
    assert short_answer(EXAMPLE) == "1.3 · 가상구"
    # 채점하지 않는 계약월은 빼고, 행 사이는 빗금으로 나눈다.
    months = replace(EXAMPLE, columns=(MONTH, INT), rows=(("202401", 1200), ("202402", 7)))
    assert short_answer(months) == "1,200 / 7"
    assert short_answer(replace(months, status=Status.NO_MATCH)) == "해당 거래 없음"


def test_review_puts_the_trap_next_to_the_answer() -> None:
    # 한 행이면 아래에 놓는다.
    assert answer_table(EXAMPLE, [("해제된 거래를 넣음", [(2.0, "나래구")])]) == [
        "|  | 비율(%) | 구 |",
        "| --- | --- | --- |",
        "| 정답 | 1.3 | 가상구 |",
        "| 함정: 해제된 거래를 넣음 | 2.0 | 나래구 |",
    ]
    # 행을 내지 않는 함정도 빠지지 않는다.
    assert answer_table(EXAMPLE, [("경계를 빠뜨림", []), ("해제된 거래를 넣음", [(2.0, "나래구")])])[3:] == [
        "| 함정: 경계를 빠뜨림 | (행 없음) |  |",
        "| 함정: 해제된 거래를 넣음 | 2.0 | 나래구 |",
    ]
    # 여러 행이면 옆에 놓고, 함정의 행이 모자란 곳은 비운다.
    two = replace(EXAMPLE, columns=(NAME, INT), rows=(("가상구", 1200), ("나래구", 7)))
    assert answer_table(two, [("해제된 거래를 넣음", [("다솜구", 1300)])]) == [
        "| 구 (정답) | 건수 (정답) | 구 (함정: 해제된 거래를 넣음) | 건수 (함정: 해제된 거래를 넣음) |",
        "| --- | --- | --- | --- |",
        "| 가상구 | 1,200 | 다솜구 | 1,300 |",
        "| 나래구 | 7 |  |  |",
    ]


# 기간


@pytest.mark.parametrize(
    ("period", "label", "start", "end"),
    [
        (year(2024), "2024년", date(2024, 1, 1), date(2025, 1, 1)),
        (years(2020, 2025), "2020년부터 2025년까지", date(2020, 1, 1), date(2026, 1, 1)),
        (half(2024, 1), "2024년 상반기", date(2024, 1, 1), date(2024, 7, 1)),
        (half(2024, 2), "2024년 하반기", date(2024, 7, 1), date(2025, 1, 1)),
        (quarter(2024, 1), "2024년 1분기", date(2024, 1, 1), date(2024, 4, 1)),
        (quarter(2024, 4), "2024년 4분기", date(2024, 10, 1), date(2025, 1, 1)),
        (month(2024, 2), "2024년 2월", date(2024, 2, 1), date(2024, 3, 1)),
        (month(2024, 12), "2024년 12월", date(2024, 12, 1), date(2025, 1, 1)),
    ],
)
def test_periods(period: Period, label: str, start: date, end: date) -> None:
    assert (str(period), period.start, period.end) == (label, start, end)
    assert period.has("x") == f"x >= DATE '{start}' AND x < DATE '{end}'"


class NoDb:
    """Pool 자리에 넣는 것. 기간과 구는 DB 없이 뽑는다."""


def draws(n: int = 2_000) -> list[Draw]:
    return [Draw(NoDb(), "시험", "A01", attempt) for attempt in range(n)]  # type: ignore[arg-type]


def test_periods_stay_inside_the_data() -> None:
    # 2026년은 10월까지 있다. 4분기와 하반기는 다 차지 않아 묻지 않는다.
    assert {str(d.year()) for d in draws()} == {f"{y}년" for y in range(2020, 2026)}
    assert {str(d.half()) for d in draws()} == {f"{y}년 {h}반기" for y in range(2020, 2026) for h in "상하"}
    quarters = {str(d.quarter()) for d in draws()}
    assert len(quarters) == 27 and "2026년 3분기" in quarters and "2026년 4분기" not in quarters
    months = {d.month_number() for d in draws()}
    assert len(months) == 82 and min(months) == (2020, 1) and max(months) == (2026, 10)


def test_periods_start_where_the_column_starts() -> None:
    assert min(d.quarter(first=(2025, 1)).start for d in draws()) == date(2025, 1, 1)
    assert min(d.month(first=(2021, 11)).start for d in draws()) == date(2021, 11, 1)
    # 분기의 첫 달이 시작보다 앞이면 그 분기에는 값이 없는 달이 있다.
    assert min(d.quarter(first=(2021, 11)).start for d in draws()) == date(2022, 1, 1)


def test_draw_repeats_with_the_same_seed_and_changes_with_the_attempt() -> None:
    def three(seed: str, template_id: str, attempt: int) -> list[str]:
        return Draw(NoDb(), seed, template_id, attempt).gus(3)  # type: ignore[arg-type]

    assert three("a", "A01", 0) == three("a", "A01", 0)
    others = [three("b", "A01", 0), three("a", "A02", 0), three("a", "A01", 1)]
    assert three("a", "A01", 0) not in others
    assert all(len(set(d.gus(3))) == 3 for d in draws(200))
    # 난수의 수열이 바뀌면 굳힌 문항을 다시 만들 수 없다. Python 판을 올렸을 때 여기서 드러난다.
    assert three("시험", "A01", 0) == ["종로구", "용산구", "금천구"]


def test_example_in_the_prompt_is_never_asked() -> None:
    # 2024년 강남구 건수는 시스템 프롬프트에 예로 적혀 있다. 25개 구 × 6년에서 그것 하나만 빠진다.
    asked, refused = set(), 0
    for attempt in range(2_000):
        try:
            asked.add(TEMPLATES["A01"].fill(Draw(NoDb(), "시험", "A01", attempt)).question)  # type: ignore[arg-type]
        except Rejected:
            refused += 1
    assert len(asked) == 25 * 6 - 1 and refused > 0
    assert not any("강남구" in question and "2024년" in question for question in asked)


def test_nothing_to_pick_is_a_rejection() -> None:
    with pytest.raises(Rejected, match="단지"):
        draws(1)[0].pick([], what="단지")


@pytest.mark.parametrize(
    ("name", "squeezed"),
    [
        ("가온 타운(주상복합)", "가온타운"),
        ("가온타운(101동~105동) 2차", "가온타운2차"),
        ("가온타운", "가온타운"),
        ("(가상)", ""),
    ],
)
def test_squeeze(name: str, squeezed: str) -> None:
    assert squeeze(name) == squeezed


def test_pool_asks_the_same_query_once() -> None:
    class Counting:
        asked: ClassVar[list[str]] = []

        def execute(self, query: str) -> Counting:
            self.asked.append(query)
            return self

        def fetchall(self) -> list[tuple[None]]:
            return [(None,)]

    conn = Counting()
    pool = Pool(conn)  # type: ignore[arg-type]
    assert pool.number("SELECT 1") == 0 and pool.rows("SELECT 1") == [(None,)]
    assert conn.asked == ["SELECT 1"]


# 틀의 수와 dev의 나누기


def test_eighty_four_templates_fourteen_each() -> None:
    assert sorted(TEMPLATES) == [f"{letter}{number:02d}" for letter in "ABCDEF" for number in range(1, 15)]
    assert all(template.category == CATEGORIES[template_id[0]] for template_id, template in TEMPLATES.items())
    assert len({template.aim for template in TEMPLATES.values()}) == 84


def test_dev_takes_four_from_each_category() -> None:
    for seed in (SEED, "다른 seed"):
        dev = dev_ids(seed, "v0.2")
        assert dev <= set(TEMPLATES)
        assert Counter(i[0] for i in dev) == dict.fromkeys("ABCDEF", 4)
        assert sum(i in dev for i in ("F01", "F02", "F03", "F04", "F05", "F06", "F07")) == 2
        assert dev == dev_ids(seed, "v0.2")
    assert dev_ids(SEED, "v0.2") != dev_ids("다른 seed", "v0.2")
    # 어느 틀이든 dev에 뽑힐 수 있고, 시험에 남을 수도 있다.
    drawn = [dev_ids(str(n), "v0.2") for n in range(100)]
    assert set.union(*map(set, drawn)) == set(TEMPLATES)
    assert not set.intersection(*map(set, drawn))


# 굳힌 문항 파일. 정답이 맞는지는 check 명령(DB)과 recount.py(원본 XML)가 본다


@pytest.fixture(scope="module")
def frozen() -> dict[str, list[Question]]:
    folder = Path(__file__).parents[1] / questions_dir("v0.2")
    return {split: load_questions(questions_path(folder, split)) for split in SPLITS}


def test_frozen_files_hold_the_split_of_the_seed(frozen: dict[str, list[Question]]) -> None:
    dev = dev_ids(SEED, "v0.2")
    assert [question.id for question in frozen["dev"]] == sorted(dev)
    assert [question.id for question in frozen["test"]] == sorted(set(TEMPLATES) - dev)


def test_frozen_questions_keep_the_agreed_shape(frozen: dict[str, list[Question]]) -> None:
    questions = [question for part in frozen.values() for question in part]
    assert len({question.question for question in questions}) == 84
    assert Counter(q.status for q in questions) == {
        Status.ANSWERED: 70,
        Status.OUT_OF_SCOPE: 7,
        Status.NO_MATCH: 7,
    }
    for question in questions:
        assert question.category == CATEGORIES[question.id[0]] and question.aim == TEMPLATES[question.id].aim
        assert set(question.rules) <= set(RULE_MEANINGS)
        # 답을 프롬프트에 예로 보여 준 것과 같다.
        assert "은마" not in question.question
        if question.status is Status.OUT_OF_SCOPE:
            assert (question.sql, question.columns, question.rows, question.traps) == (None, (), (), ())
            continue
        assert question.sql is not None and 1 <= len(question.rows) <= MAX_ROWS
        assert all(len(row) == len(question.columns) for row in question.rows)
        assert all(value is not None for row in question.rows for value in row)
        # trade_id는 넣을 때마다 바뀌는 번호라 다른 DB에서 같은 답이 나오지 않는다.
        assert "trade_id" not in question.sql + "".join(trap.sql for trap in question.traps)
        if question.status is Status.NO_MATCH:
            assert question.rows == ((0,),)


# 원본 XML을 따로 읽는 코드


def test_recount_reads_the_same_deals_as_the_loader(tmp_path: Path) -> None:
    key = UnitKey("11110", "202407")
    items = items_for(key, 3, floor="-1", dealAmount="112,000", rgstDate="24.09.30")
    items[0].update(cdealType="O", cdealDay="24.08.01", rgstDate=" ", aptNm="가상 단지(1차)")
    items[2].update(landLeaseholdGbn="Y")
    page = make_page(items)
    folder = tmp_path / key.lawd_cd / key.deal_ym
    folder.mkdir(parents=True)
    (folder / "page_001.xml").write_bytes(page)

    trades = [item_to_trade(item, key, i) for i, item in enumerate(parse_envelope(page).items, start=1)]
    deals = list(recount.deals_from_xml(tmp_path))
    assert [
        (d.dong, d.seq, d.name, d.day, d.amount, d.area, d.floor, d.built, d.how, d.agent, d.seller, d.buyer)
        for d in deals
    ] == [
        (
            t.umd_nm,
            t.apt_seq,
            t.apt_nm,
            t.deal_date,
            t.deal_amount_manwon,
            t.exclu_use_ar,
            t.floor,
            t.build_year,
            t.dealing_gbn,
            t.estate_agent_sgg_nm,
            t.sler_gbn,
            t.buyer_gbn,
        )
        for t in trades
    ]
    assert [(d.registered, d.cancelled) for d in deals] == [(t.rgst_date, t.cdeal_day) for t in trades]
    assert deals[0].gu == "종로구" and deals[0].cancelled == date(2024, 8, 1) and deals[1].cancelled is None
    assert [d.leased for d in deals] == [t.land_leasehold_gbn == "Y" for t in trades] == [False, False, True]


def test_recount_leaves_out_a_unit_that_stopped_halfway(tmp_path: Path) -> None:
    """받다가 멈춘 <계약월>.tmp 폴더는 적재가 읽지 않는다. 다시 세는 쪽도 읽지 않아야 같은 거래를 센다."""
    for name, number in (("202407", 3), ("202408.tmp", 2)):
        folder = tmp_path / "11110" / name
        folder.mkdir(parents=True)
        (folder / "page_001.xml").write_bytes(make_page(items_for(UnitKey("11110", name[:6]), number)))
    assert len(list(recount.deals_from_xml(tmp_path))) == 3
