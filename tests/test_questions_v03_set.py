"""v0.3 세트의 80문항을 한꺼번에 만들어, 그 파일이 뒤의 명령을 모두 지나는지 본다.

종류마다의 테스트 파일은 제 틀만 보고 거래도 저마다 다르게 고쳐 싣는다. 여기서는 그 거래를 한 도시에 모아 다섯 종류를
함께 뽑는다. 만든 파일은 정답을 SQL 없이 다시 세기(recount_v03.py), 확인(questions check), 검수할 글(questions review),
요금 없는 채점 확인(evaluate check가 부르는 가짜 답 시험)을 지나야 한다.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import pytest
from conftest import AgentDb, temporary_agent, temporary_schema, use_agent_env
from fake_city import load_city
from recount import Book, deals_of
from recount_v03 import READABLE, differences
from test_questions_v03_g import apart
from test_questions_v03_i import more_trades
from test_questions_v03_k import make_trades

from real_estate_qa_agent.answer import STATUS_LABELS, Status
from real_estate_qa_agent.evaluate.selfcheck import selfcheck
from real_estate_qa_agent.questions import SEEDS, SPLITS, questions_path, record_path
from real_estate_qa_agent.questions.__main__ import main
from real_estate_qa_agent.questions.build import build_records, build_set, dev_ids, write_set
from real_estate_qa_agent.questions.draft import CATEGORIES, RULE_MEANINGS
from real_estate_qa_agent.questions.spec import Question, RowOrder, load_questions
from real_estate_qa_agent.questions.templates import templates_of
from real_estate_qa_agent.sqltool import SqlTool

# 세트를 굳힐 때 쓰는 seed(SEEDS)는 여기서 쓰지 않는다.
SEED = "명령줄"


@dataclass(frozen=True)
class City:
    book: Book
    db: AgentDb
    trades: int
    cancelled: int


@pytest.fixture(scope="module")
def city() -> Iterator[City]:
    with temporary_schema() as owner, temporary_agent(owner) as agent_db:
        # apart는 구의 건수를 서로 다르게 맞추므로 거래를 다 더한 뒤 마지막에 거친다.
        trades = apart([*make_trades(), *more_trades()])
        load_city(owner, trades)
        yield City(Book(deals_of(trades)), agent_db, len(trades), sum(t.cdeal_type is not None for t in trades))


@pytest.fixture(scope="module")
def folder(city: City, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """v0.3 세트의 파일 넷이 든 폴더. 명령(build)도 같은 파일을 쓰는지는 아래에서 따로 본다."""
    made, drawn = tmp_path_factory.mktemp("v0.3") / "questions", build_set(city.db.agent, SEED, "v0.3")
    now = datetime(2026, 12, 26, tzinfo=UTC)
    write_set(made, drawn, build_records(city.db.agent, SEED, drawn, now=now, version="v0.3"))
    return made


def load(folder: Path) -> dict[str, list[Question]]:
    return {split: load_questions(questions_path(folder, split)) for split in SPLITS}


def test_seed_of_the_frozen_set_is_not_used_here() -> None:
    assert SEED not in SEEDS.values()


def test_the_set_holds_every_question_once_with_right_answers(city: City, folder: Path) -> None:
    parts = load(folder)
    ids = {split: [question.id for question in part] for split, part in parts.items()}
    assert ids["dev"] == sorted(dev_ids(SEED, "v0.3"))
    assert sorted(ids["dev"] + ids["test"]) == list(templates_of("v0.3")) == sorted(READABLE)
    assert (len(ids["dev"]), len(ids["test"])) == (24, 56)

    questions = [*parts["dev"], *parts["test"]]
    assert len({question.question for question in questions}) == 80
    assert [line for question in questions for line in differences(question, city.book)] == []
    for question in questions:
        assert question.category == CATEGORIES[question.id[0]]
        assert set(question.rules) <= set(RULE_MEANINGS)
        assert (question.sql is None) == (question.status is Status.OUT_OF_SCOPE)
        assert "trade_id" not in "".join([question.sql or "", *(trap.sql for trap in question.traps)])


def test_records_of_dev_say_nothing_about_the_test_questions(city: City, folder: Path) -> None:
    parts = load(folder)
    assert sorted(path.name for path in folder.iterdir()) == [
        *("build_dev.json", "build_test.json", "dev.jsonl", "test.jsonl"),
    ]
    for split, other in (("dev", "test"), ("test", "dev")):
        text = record_path(folder, split).read_text("utf-8")
        record = json.loads(text)
        assert (record["set"], record["seed"], record["split"]) == ("v0.3", SEED, split)
        assert set(record["draws"]) == {question.id for question in parts[split]}
        assert not [question.id for question in parts[other] if question.id in text]
        assert record["questions"] == len(parts[split])
        assert record["with_sql"] == sum(question.sql is not None for question in parts[split])
        assert record["traps"] == sum(len(question.traps) for question in parts[split])
        assert record["rejected"] == sum(sum(draw["rejected"].values()) for draw in record["draws"].values())
        assert (record["data"]["trades"], record["data"]["cancelled"]) == (city.trades, city.cancelled)


def test_the_command_writes_the_same_files_and_never_over_old_ones(
    city: City, folder: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_agent_env(city.db, monkeypatch)
    again = tmp_path / "questions"
    command = ["build", "--seed", SEED, "--dir", str(again)]
    assert main(command) == 0
    for split in SPLITS:
        assert questions_path(again, split).read_bytes() == questions_path(folder, split).read_bytes()
        old, new = (json.loads(record_path(where, split).read_text("utf-8")) for where in (folder, again))
        assert old | {"made_at": ""} == new | {"made_at": ""}

    before = {path.name: path.read_bytes() for path in again.iterdir()}
    assert main(command) == 1
    assert {path.name: path.read_bytes() for path in again.iterdir()} == before


def test_the_files_pass_the_check_and_the_review(
    city: City, folder: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    use_agent_env(city.db, monkeypatch)
    parts, out = load(folder), tmp_path / "review"
    questions = [*parts["dev"], *parts["test"]]
    with_sql = sum(question.sql is not None for question in questions)
    traps = sum(len(question.traps) for question in questions)
    assert main(["check", "--dir", str(folder)]) == 0
    said = capsys.readouterr().err
    assert f"80문항 확인: 정답 SQL {with_sql}개의 결과가" in said and f"함정 SQL {traps}개의 답은" in said

    assert main(["review", "--dir", str(folder), "--out", str(out)]) == 0
    for split, other in (("dev", "test"), ("test", "dev")):
        text, part = (out / f"{split}.md").read_text("utf-8"), parts[split]
        assert text.startswith(f"# 검수: v0.3 {'dev' if split == 'dev' else '시험'} {len(part)}문항\n")
        assert all(question.question in text for question in part)
        assert not any(question.question in text for question in parts[other])
        assert all(question.sql in text for question in part if question.sql)
        assert all(f"함정: {trap.mistake}" in text for question in part for trap in question.traps)
        assert text.count("채점은 행의 순서를 보지 않는다") == sum(q.row_order is RowOrder.ANY for q in part)
        for status in (Status.NO_MATCH, Status.OUT_OF_SCOPE):
            told = f"정답: **{STATUS_LABELS[status]}** (status만 채점한다)"
            assert text.count(told) == sum(question.status is status for question in part)
        for rule, meaning in RULE_MEANINGS.items():
            assert (f"\n- {rule}: {meaning}\n" in text) == any(rule in question.rules for question in part), rule


def test_the_files_pass_the_free_grading(city: City, folder: Path) -> None:
    questions = [question for part in load(folder).values() for question in part]
    counts, problems = selfcheck(questions, SqlTool(city.db.agent))
    assert problems == []
    traps = Counter(f"함정 답 {n}" for question in questions for n, _ in enumerate(question.traps, start=1))
    assert counts == {"정답": 80, "빈 답": 80, "상수 답": 80, **traps}
