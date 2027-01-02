"""평가 계획 문서(docs/evaluation_v0.3.md)에 적은 값이 코드와 같은지 견준다.

계획은 시험 세트를 돌리기 전에 굳힌 것이다. 그 뒤에 코드가 달라지면 여기서 걸린다. 다음 판에서 프롬프트나 도구, 채점
규칙을 고치기 시작하면 이 파일을 지운다. v0.3의 값은 태그 v0.3의 코드에 남는다. v0.4는 그것들을 고치지 않아 남겨 두었고,
판을 올리며 달라진 둘(결과를 쓰는 폴더의 판과 비용 상한)만 v0.3의 값을 여기에 적어 견준다.

시험 문항 파일에서는 수만 센다(count). 단언에 문항을 그대로 넣으면 실패했을 때 그 글이 화면과 자동 검사의 로그에
찍힌다. 비용의 어림과 자료의 행 수는 견줄 값이 저장소에 없어 보지 않는다.
"""

from __future__ import annotations

import argparse
import re
from collections.abc import Callable, Mapping
from datetime import datetime
from decimal import Decimal
from fractions import Fraction
from importlib import import_module
from pathlib import Path
from statistics import NormalDist
from typing import Any

import pytest

from real_estate_qa_agent import paths, scope
from real_estate_qa_agent.answer import Status
from real_estate_qa_agent.evaluate import REPEATS, SETS, conditions
from real_estate_qa_agent.evaluate import __main__ as cli
from real_estate_qa_agent.evaluate.causes import CAUSES, causes_path
from real_estate_qa_agent.evaluate.conditions import build_conditions
from real_estate_qa_agent.evaluate.grade import FAILURE_LABELS
from real_estate_qa_agent.evaluate.paired import (
    ALPHA,
    RESAMPLES,
    SEED,
    TAIL,
    cannot_pair,
    not_judged,
    rules_written,
    sign_test,
    verdict,
)
from real_estate_qa_agent.evaluate.summary import PASS_MODEL, PASS_SET, pass_rows
from real_estate_qa_agent.pricing import price_of
from real_estate_qa_agent.prompt import load_prompt
from real_estate_qa_agent.questions import SET_LETTERS
from real_estate_qa_agent.questions.compare import same_value
from real_estate_qa_agent.questions.draft import CATEGORIES, PARTLY_OUT, RULE_MEANINGS
from real_estate_qa_agent.questions.spec import Column, Kind, Question, load_questions
from real_estate_qa_agent.report import KST
from real_estate_qa_agent.sqltool import SqlLimits

PLAN = Path(__file__).resolve().parents[1] / "docs" / "evaluation_v0.3.md"
COMMAND = "uv run python -m real_estate_qa_agent.evaluate "
AFTERWARDS = "실행 뒤에 알게 된 것"  # 이 절은 시험 뒤에 쓴다
PLAN_VERSION = "v0.3"  # 그때의 paths.RUN_VERSION
PLAN_TOTAL_LIMIT_USD = 80  # 그때의 records.TOTAL_LIMIT_USD

MODEL_LABELS = {PASS_MODEL: "대표 모델", "claude-sonnet-5-6": "둘째 모델"}
TIMES = {1: "한 번씩", 3: "세 번씩"}

# 실행할 때 정해지는 것(문항 번호의 목록, 커밋)과, 표가 아니라 글로 적은 것(Python과 PostgreSQL의 판).
NOT_IN_THE_TABLES = {"question_ids", "commit", "packages.python", "postgresql"}


@pytest.fixture(autouse=True)
def _committed(monkeypatch: pytest.MonkeyPatch) -> None:
    """시험 세트의 조건은 커밋하지 않은 변경이 없을 때만 만들어진다. 이 테스트는 고치는 도중에도 돈다."""
    monkeypatch.setattr(conditions, "git_state", lambda: ("a" * 40, False))


def section(title: str) -> str:
    """그 제목 바로 아래의 글. 다음 제목(작은 제목까지) 앞에서 끝난다."""
    _, rest = re.split(rf"\n##+ {re.escape(title)}\n", PLAN.read_text(encoding="utf-8"), maxsplit=1)
    return re.split(r"\n##+ ", rest, maxsplit=1)[0]


def tables(title: str) -> list[list[list[str]]]:
    """그 제목 아래에 있는 표들. 표마다 첫 줄이 머리이고 구분선은 뺀다."""
    found, current = [], []
    for line in [*section(title).splitlines(), ""]:
        if line.startswith("|"):
            current.append([cell.strip().strip("`") for cell in line.strip("|").split("|")])
        elif current:
            found.append([current[0], *current[2:]])
            current = []
    return found


def commands(kind: str) -> list[argparse.Namespace]:
    """'돌리는 순서'에 적은 명령 가운데 그 종류의 것. 명령줄이 읽는 그대로 읽는다."""
    lines = [line.removeprefix(COMMAND) for line in section("돌리는 순서").splitlines() if line.startswith(COMMAND)]
    asked = [cli._parser().parse_args(line.split()) for line in lines]
    return [args for args in asked if args.command == kind]


def same_of(args: argparse.Namespace) -> dict[str, Any]:
    """그 명령으로 시작한 실행의 조건 파일에 적힐 값(same). 문항 번호의 목록은 비워 둔다."""
    return build_conditions(
        set_name=args.set,
        questions_file=cli._questions_file(args.set),
        questions=[],
        repeats=args.repeats or REPEATS[args.set],
        model=args.model,
        limits=SqlLimits(),
        prompt=load_prompt(args.prompt_version),
        server="",
        now=datetime.now(KST),
    )["same"]


def flat(values: Mapping[str, Any]) -> dict[str, str]:
    """조건 파일의 값을 표에 적은 모양으로: 묶음은 '묶음.이름'으로 펴고 해시는 앞 12자리만 남긴다."""
    cells: dict[str, str] = {}
    for name, value in values.items():
        if isinstance(value, dict):
            cells |= {f"{name}.{inner}": cell for inner, cell in flat(value).items()}
        else:
            cells[name] = value[:12] if name.endswith("_sha256") else str(value)
    return cells


def count(set_name: str, wanted: Callable[[Question], bool] = lambda question: True) -> int:
    """그 세트의 문항 가운데 조건에 드는 것의 수. 문항은 돌려주지 않는다."""
    return sum(wanted(question) for question in load_questions(cli._questions_file(set_name)))


def with_table(question: Question) -> bool:
    return question.status is Status.ANSWERED


def asks(marks: str) -> Callable[[Question], bool]:
    """번호가 marks에 있는 정답 규칙(①, ⑤처럼)을 묻는 문항인지."""
    names = {name for name, meaning in RULE_MEANINGS.items() if meaning.endswith(tuple(f"규칙 {m})." for m in marks))}
    return lambda question: any(name in names for name in question.rules)


# ---- 실행 다섯


def test_runs_are_the_same_everywhere() -> None:
    names = [args.name for args in commands("run")]
    assert names == [row[0] for row in tables("재는 것")[0][1:]]
    assert names == [row[0] for row in tables("굳힌 값")[0][1:]]
    assert [*names, "합"] == [row[0] for row in tables("돌리는 순서")[0][1:]]
    assert names == [args.name for args in commands("grade")]
    body, _, _ = PLAN.read_text(encoding="utf-8").partition(f"\n## {AFTERWARDS}\n")
    assert set(names) == set(re.findall(r"`((?:v0\.2-)?test-p\d(?:-\w+)?)`", body))


def test_what_each_run_asks() -> None:
    for args, row in zip(commands("run"), tables("재는 것")[0][1:], strict=True):
        version, split = SETS[args.set]
        repeats, number = args.repeats or REPEATS[args.set], count(args.set)
        assert split == "test"
        assert row[1:3] == [
            f"{version}의 시험 {number}개를 {TIMES[repeats]}, {MODEL_LABELS[args.model]}, 판 {args.prompt_version}",
            str(number * repeats),
        ]
        price_of(args.model)  # 가격표에 없는 모델이면 오류가 난다
    for model, label in MODEL_LABELS.items():
        assert f"{label}은 `{model}`" in section("재는 것")


def test_frozen_values_are_the_ones_the_commands_will_use() -> None:
    (header, *rows), (_, *common) = tables("굳힌 값")
    for args, row in zip(commands("run"), rows, strict=True):
        used = {name: value for name, value in flat(same_of(args)).items() if name not in NOT_IN_THE_TABLES}
        assert dict(zip(header[1:], row[1:], strict=True)) == {name: used.pop(name) for name in header[1:]}
        assert {name: value for name, value, _ in common} == used


def test_grading_commands_come_after_and_write_to_the_results_folder() -> None:
    assert [args.command for args in (*commands("run"), *commands("grade"), *commands("compare"))] == [
        line.removeprefix(COMMAND).split()[0]
        for line in section("돌리는 순서").splitlines()
        if line.startswith(COMMAND)
    ]
    graded = commands("grade")
    assert {args.out for args in (*graded, *commands("compare"))} == {Path("results") / PLAN_VERSION}
    # 공개된 문서에 번호가 적힌 문항을 뺀 숫자는 v0.2의 시험 문항에서만 함께 적는다.
    sets = {args.name: args.set for args in commands("run")}
    assert [bool(args.without) for args in graded] == [sets[args.name] == PASS_SET for args in graded]


def test_each_run_can_finish_under_its_limit() -> None:
    _, *rows = tables("돌리는 순서")[0]
    dollars, minutes = ({row[0]: Decimal(row[i]) for row in rows} for i in (1, 2))
    # 합은 반올림하기 전의 값을 더한 것이라, 표의 다섯 줄을 더한 것과 줄마다 반 단위까지 다를 수 있다.
    assert abs(dollars.pop("합") - sum(dollars.values())) <= Decimal("0.05") * len(dollars)
    assert abs(minutes.pop("합") - sum(minutes.values())) <= Decimal("0.5") * len(minutes)
    runs = commands("run")
    assert all(dollars[args.name] < args.max_usd for args in runs)
    spent = Decimal(re.search(r"v0\.3에 쓴 돈은 ([\d.]+)달러", section("돌리는 순서"))[1])
    assert spent + sum(args.max_usd for args in runs) < 60 < PLAN_TOTAL_LIMIT_USD
    assert f"모두 더한 상한은 {PLAN_TOTAL_LIMIT_USD}달러다" in section("돌리는 순서")


# ---- 문항과 자료의 수


def test_numbers_of_questions() -> None:
    kinds = [
        [f"{letter} {CATEGORIES[letter]}", str(count("test", lambda question, letter=letter: question.id[0] == letter))]
        for letter in SET_LETTERS["v0.3"]
    ]
    assert tables("재는 것")[1][1:] == [*kinds, ["합", str(count("test"))]]
    text, table_only = section("재는 것"), count("test", with_table)
    assert f"정답의 `status`가 '답함'인 {table_only}문항은" in text
    assert f"나머지 {count('test') - table_only}문항은 `status`만 본다" in text
    assert f"dev 문항(v0.3의 {count('dev')}개와 v0.2의 {count('v0.2-dev')}개)" in text


def test_kind_h_asks_eight_rules_twice_each() -> None:
    assert "H는 판 3이 말하지 않는 상황 여덟을 둘씩 묻는다" in section("재는 것")
    assert "판 4에는 그 여덟 가운데 셋을 적었고" in section("재는 것")
    assert [count("test", lambda q, mark=mark: q.id[0] == "H" and asks(mark)(q)) for mark in "①②③④⑤⑥⑦⑧"] == [2] * 8
    assert len(rules_written(3, 4)) == 3


def test_data_is_the_one_the_code_answers_from() -> None:
    assert f"자료는 {scope.REGION_LABEL}, 계약월 {scope.FIRST_MONTH} ~ {scope.LAST_MONTH}의" in section("재는 것")
    assert f"{scope.FETCHED_ON}에 받았다" in section("재는 것")


def test_numbers_behind_the_intervals() -> None:
    new, old = count("test"), count(PASS_SET)
    new_table, old_table = count("test", with_table), count(PASS_SET, with_table)
    assert (
        f"v0.3의 시험에서 {new}(표까지 채점한 문항 {new_table}, `status`만 채점한 문항 {new - new_table}), "
        f"v0.2의 시험에서 {old}({old_table}과 {old - old_table})이다"
    ) in section("세는 규칙")

    def lowest(questions: int) -> str:
        """모두 맞혔을 때 Wilson 구간의 아래쪽. p가 1이면 식이 n / (n + z²)로 줄어든다."""
        return f"{100 * questions / (questions + NormalDist().inv_cdf(0.975) ** 2):.1f}%"

    assert (
        f"{new}문항을 세 번씩 모두 맞혀도 95% 구간의 아래쪽은 {lowest(new)}이고, "
        f"종류 하나의 10문항에서는 {lowest(10)}다"
    ) in section("한계")


# ---- 기준과 판정


def test_pass_criteria() -> None:
    first_five = count(PASS_SET, with_table)
    runs = [REPEATS[PASS_SET] * number for number in (first_five, count(PASS_SET) - first_five, count(PASS_SET))]
    header, *rows = tables("통과 기준")[0]
    assert header[2] == f"{runs[2]}번이 모두 채점되면"
    assert [row[:2] for row in rows] == [row[:2] for row in pass_rows([])]
    # 비율을 횟수로 바꿔 적은 것: 80%, 80%, 5%
    assert [row[2] for row in rows] == [
        f"{runs[0]}번 가운데 {runs[0] * 80 // 100}번 이상",
        f"{runs[1]}번 가운데 {runs[1] * 80 // 100}번 이상",
        f"{runs[2]}번 가운데 {runs[2] * 5 // 100}번 이하",
    ]


def test_judgement() -> None:
    text = section("두 판을 견주는 판정")
    assert [row[1] for row in tables("두 판을 견주는 판정")[0][1:]] == [verdict(6, 0), verdict(0, 6), verdict(5, 0)]
    assert text.count(f"p가 {float(ALPHA)}보다") == 3
    assert f"{RESAMPLES:,}번 하고 양 끝에서 {float(100 * TAIL)}%씩 버린 것이다" in text
    assert f"씨앗 {SEED}" in text


def test_only_the_planned_pair_is_judged() -> None:
    runs = {args.name: same_of(args) for args in commands("run")}
    judged, only_numbers = commands("compare")
    assert f"`{judged.base}`과 `{judged.new}`에서 문항마다 맞은 횟수" in section("두 판을 견주는 판정")
    assert f"`{only_numbers.base}`, `{only_numbers.new}`)은 숫자만 적고" in section("두 판을 견주는 판정")
    for args in (judged, only_numbers):
        assert cannot_pair(runs[args.base], runs[args.new]) is None
    assert not_judged(runs[judged.base], runs[judged.new]) == []
    assert not_judged(runs[only_numbers.base], runs[only_numbers.new]) == [
        f"대표 모델({PASS_MODEL})의 두 실행이 아닙니다"
    ]


def test_how_to_read_the_judgement() -> None:
    runs = {args.name: args.prompt_version for args in commands("run")}
    judged = commands("compare")[0]
    written = rules_written(runs[judged.base], runs[judged.new])
    text = section("판정을 읽는 법")
    marks = "".join(re.findall(r"\((?:규칙 )?([①-⑪])\)", text))
    assert [RULE_MEANINGS[name].endswith(f"규칙 {mark}).") for name, mark in zip(written, marks, strict=True)] == [
        True
    ] * 3

    asked = count("test", lambda question: any(name in written for name in question.rules))
    assert asked == count("test", lambda question: question.id[0] == "H" and asks(marks)(question))
    assert f"시험에서 이 셋을 묻는 문항은 {asked}개이고 모두 H다" in text
    header, *rows = tables("판정을 읽는 법")[0]
    assert header[:2] == [f"규칙 셋을 묻는 {asked}문항", f"나머지 {count('test') - asked}문항"]

    def moved(cell: str, verb: str) -> int:
        """'6개가 는다'의 6. '그대로다'는 0이다."""
        return 0 if cell == "그대로다" else int(re.fullmatch(rf"(\d+)개가 {verb}", cell)[1])

    for written_ones, others, p, said in rows:
        more, fewer = moved(written_ones, "는다"), moved(others, "준다")
        assert (Fraction(p), said) == (sign_test(more, fewer), verdict(more, fewer))


# ---- 채점 규칙, 갈래, 답 글


def test_rounding_examples() -> None:
    one_place = Column("값", Kind.REAL, 1)
    assert "정답이 12.25이면 12.2와 12.3이 모두 맞고, 정답이 12.34이면 12.39도 맞다" in section("세는 규칙")
    assert same_value(one_place, 12.25, 12.2) and same_value(one_place, 12.25, 12.3)
    assert same_value(one_place, 12.34, 12.39) and not same_value(one_place, 12.34, 12.4)


def test_names_of_failures_and_causes() -> None:
    text = section("실패 갈래와 세부 원인")
    assert f"먼저 맞는 것이다: {', '.join(FAILURE_LABELS.values())}." in text
    assert tuple(row[0] for row in tables("실패 갈래와 세부 원인")[0][1:]) == CAUSES
    assert f"`results/{PLAN_VERSION}/{causes_path('<실행 이름>').name}`" in text


def test_numbers_of_questions_whose_answer_text_is_read() -> None:
    def names_could_be_swapped(question: Question) -> bool:
        labels = sum(column.kind is Kind.LABEL for column in question.columns)
        return labels > 0 or len(question.columns) > 1

    rows = tables("답 글에서 따로 셀 것")[0][1:]
    assert [int(row[2]) for row in rows] == [
        count("test", names_could_be_swapped),
        count("test", lambda question: question.id[0] == "K"),
        count("test", lambda question: asks("①⑦⑩⑪")(question) or PARTLY_OUT in question.rules),
        count("test", asks("⑤")),
        count("test"),
    ]
    text = section("답 글에서 따로 셀 것")
    assert "정답 규칙 ①, ⑦, ⑩, ⑪을 묻는 문항" in text and "정답 규칙 ⑤를 묻는 문항" in text
    assert f"두 실행의 답 {2 * REPEATS['test'] * count('test')}개" in text


def test_names_that_must_not_change_are_in_the_code() -> None:
    seen = 0
    for line in section("시험 뒤에 고치지 않을 것").splitlines():
        module = None
        for name in re.findall(r"`([^`]+)`", line) if line.startswith("- ") else ():
            if name.endswith("/"):
                assert (paths.repo_root() / name).is_dir()
            elif name.endswith(".py"):
                module = import_module("real_estate_qa_agent." + name.removesuffix(".py").replace("/", "."))
            else:
                # 'PASS_'처럼 밑줄로 끝나는 것은 그렇게 시작하는 이름들을 가리킨다.
                assert any(found.startswith(name) if name.endswith("_") else found == name for found in vars(module))
            seen += 1
    assert seen > 10
