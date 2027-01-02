"""검색을 한 번 돌린 것(실행)이 results/<판>/에 남기는 파일과 그 조건.

    <실행 이름>_conditions.json   무엇으로 잰 것인지: 질문 파일의 해시, 커밋, 방법마다의 설정, 검색한 법령
    <실행 이름>_rankings.jsonl    문항마다, 방법마다 위 20개 조문과 점수(rankings.py)
    <실행 이름>_overlaps.jsonl    정답 조문마다 질문의 낱말이 얼마나 들어 있는지
    <실행 이름>_grades.jsonl      문항마다의 채점
    <실행 이름>_summary.md        요약(summary.py)

앞의 셋은 검색하는 쪽(search/)이 start_run()과 write_run()으로 쓰고, 뒤의 둘은 grade 명령이 쓴다. 쓸 때와 읽을 때 같은
확인을 거치므로, 채점할 수 없는 실행은 파일이 생기지 않는다.

실행 이름은 dev나 test로 시작한다(dev, dev-arctic, test). 이름이 어느 질문으로 잰 것인지를 말하므로, 시험 결과를 보지
않는 동안에는 이 폴더에서 test로 시작하는 파일만 열지 않으면 된다.

시험은 방법마다 한 번만 재고, 그 숫자는 커밋 하나로 말할 수 있어야 한다. 그래서 커밋하지 않은 변경이 있거나 평가 계획이
아직 굳지 않았으면 시험을 시작하지 않고, 이미 있는 실행은 dev도 시험도 덮어쓰지 않는다.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

from .. import paths
from ..errors import EvaluateError
from ..evaluate.conditions import git_state, questions_sha256
from ..report import KST
from ..search_questions import questions_path
from ..search_questions.spec import ArticleKey, SearchQuestion, load_questions
from . import TEST_METHODS, compare
from .rankings import Ranking, arrange, dump_rankings, load_rankings

CONDITIONS = "conditions.json"
RANKINGS = "rankings.jsonl"
OVERLAPS = "overlaps.jsonl"
GRADES = "grades.jsonl"
SUMMARY = "summary.md"

_RUN_NAME = re.compile(r"(dev|test)(-[a-z0-9]+)*")


@dataclass(frozen=True)
class Law:
    """검색한 법령 하나."""

    law_id: str
    name: str
    effective: str  # 시행일(YYYY-MM-DD)
    articles: int  # 검색한 조문의 수

    def __post_init__(self) -> None:
        date.fromisoformat(self.effective)
        if not self.name or self.articles < 1:
            raise ValueError(f"법령의 이름과 조문의 수를 적어야 합니다: {self.law_id}")


@dataclass(frozen=True)
class Overlap:
    """질문 하나와 그 정답 조문 하나에서 낱말이 겹치는 정도. 낱말은 키워드 검색과 같은 방법으로 나눈다."""

    question_id: str
    article: ArticleKey
    words: int  # 질문에 있는 서로 다른 낱말의 수
    shared: int  # 그 가운데 정답 조문에도 있는 것의 수

    def __post_init__(self) -> None:
        if not 0 <= self.shared <= self.words:
            raise ValueError(f"겹친 낱말의 수가 질문의 낱말보다 많거나 0보다 작습니다: {self.question_id}")


@dataclass(frozen=True)
class Run:
    """확인을 마친 실행 하나."""

    name: str
    conditions: Mapping[str, Any]
    questions: list[SearchQuestion]
    rankings: dict[str, list[Ranking]]  # 방법마다, 질문 파일의 차례로
    overlaps: dict[tuple[str, ArticleKey], Overlap]

    @property
    def split(self) -> str:
        return split_of(self.name)

    @property
    def laws(self) -> dict[str, Law]:
        return {law["law_id"]: Law(**law) for law in self.conditions["laws"]}


def split_of(name: str) -> str:
    """실행 이름에서 어느 질문으로 잰 것인지(dev, test)를 읽는다."""
    if not _RUN_NAME.fullmatch(name):
        raise EvaluateError(
            f"실행 이름은 dev나 test로 시작하고, 뒤에 붙일 것이 있으면 붙임표와 소문자, 숫자로 적습니다: {name!r}"
        )
    return name.partition("-")[0]


def run_file(name: str, kind: str) -> Path:
    return paths.results_dir() / f"{name}_{kind}"


def _refuse_existing(name: str) -> None:
    taken = [path.name for kind in (CONDITIONS, RANKINGS, OVERLAPS) if (path := run_file(name, kind)).exists()]
    if taken:
        raise EvaluateError(
            f"{name}은(는) 이미 있는 실행입니다({', '.join(taken)}). 덮어쓰지 않습니다. dev는 다른 이름으로 돌리고, "
            "시험은 한 번만 잽니다."
        )


def start_run(name: str, *, now: datetime) -> dict[str, Any]:
    """검색을 돌리기 전에 부른다. 돌려주는 것은 write_run()에 그대로 넘긴다.

    이미 있는 실행이거나, 시험인데 평가 계획이 굳지 않았거나 커밋하지 않은 변경이 있으면 멈춘다.
    """
    split = split_of(name)
    _refuse_existing(name)
    if split == "test" and compare.HYBRID_BASELINE is None:
        raise EvaluateError(
            "평가 계획이 아직 굳지 않아 시험을 시작하지 않습니다. 하이브리드와 견줄 쪽(compare.py의 HYBRID_BASELINE)을 "
            "dev의 결과로 정해 계획과 함께 커밋한 뒤에 돌립니다."
        )
    commit, uncommitted = git_state()
    if split == "test" and (commit is None or uncommitted):
        raise EvaluateError(
            "시험은 커밋하지 않은 변경이 없는 저장소에서만 시작합니다. 어느 코드와 계획으로 낸 숫자인지 커밋 하나로 "
            "말할 수 있어야 합니다. git status를 보세요."
        )
    path = questions_path(split)
    load_questions(path)  # 검색을 다 돌린 뒤에야 질문 파일이 없거나 깨진 것을 알지 않게 한다
    return {
        "split": split,
        "questions_sha256": questions_sha256(path),
        "started_at": now.astimezone(KST).isoformat(timespec="seconds"),
        "commit": commit,
        "uncommitted": uncommitted,
    }


def write_run(
    name: str,
    started: Mapping[str, Any],
    *,
    methods: Mapping[str, Mapping[str, Any]],
    laws: Sequence[Law],
    packages: Mapping[str, str],
    rankings: Sequence[Ranking],
    overlaps: Sequence[Overlap],
) -> None:
    """실행의 파일 셋을 쓴다. 채점할 수 없는 실행이면 하나도 쓰지 않고 멈춘다.

    methods는 방법마다의 설정이다(무게, 모델의 이름과 커밋, 단위처럼 결과를 바꾸는 것). 요약에 그대로 적는다.
    """
    conditions = {
        **started,
        "methods": {method: dict(settings) for method, settings in methods.items()},
        "laws": [asdict(law) for law in laws],
        "packages": dict(packages),
    }
    _refuse_existing(name)
    _confirm(name, conditions, rankings, overlaps)
    paths.results_dir().mkdir(parents=True, exist_ok=True)
    text = json.dumps(conditions, ensure_ascii=False, indent=2) + "\n"
    run_file(name, CONDITIONS).write_text(text, encoding="utf-8", newline="\n")
    dump_rankings(run_file(name, RANKINGS), rankings)
    lines = (
        {
            "question_id": overlap.question_id,
            "law_id": overlap.article.law_id,
            "jo": overlap.article.jo,
            "words": overlap.words,
            "shared": overlap.shared,
        }
        for overlap in overlaps
    )
    text = "".join(json.dumps(line, ensure_ascii=False) + "\n" for line in lines)
    run_file(name, OVERLAPS).write_text(text, encoding="utf-8", newline="\n")


def _load_overlaps(path: Path) -> list[Overlap]:
    if not path.is_file():
        raise EvaluateError(f"낱말이 겹치는 정도를 적은 파일이 없습니다: {path.as_posix()}")
    overlaps = []
    for number, line in enumerate(path.read_text(encoding="utf-8").removesuffix("\n").split("\n"), start=1):
        try:
            raw = json.loads(line)
            article = ArticleKey(raw["law_id"], raw["jo"])
            overlaps.append(Overlap(raw["question_id"], article, raw["words"], raw["shared"]))
        except (ValueError, KeyError, TypeError) as exc:
            raise EvaluateError(
                f"{path.as_posix()}의 {number}번째 줄을 읽지 못했습니다({type(exc).__name__}: {exc})"
            ) from None
    return overlaps


def read_run(name: str) -> Run:
    """실행의 파일 셋과 질문 파일을 읽어 확인한다."""
    split_of(name)
    path = run_file(name, CONDITIONS)
    if not path.is_file():
        raise EvaluateError(f"조건 파일이 없습니다: {path.as_posix()}. 실행 이름을 확인하세요.")
    conditions = json.loads(path.read_text(encoding="utf-8"))
    return _confirm(name, conditions, load_rankings(run_file(name, RANKINGS)), _load_overlaps(run_file(name, OVERLAPS)))


def _confirm(name: str, conditions: Mapping[str, Any], rankings: Iterable[Ranking], overlaps: Iterable[Overlap]) -> Run:
    """채점할 수 있는 실행인지 본다. 아니면 까닭을 알리고 멈춘다."""
    path = questions_path(split_of(name))
    questions = load_questions(path)
    if questions_sha256(path) != conditions["questions_sha256"]:
        raise EvaluateError(f"{path.as_posix()}이(가) 이 실행을 시작할 때의 파일과 다릅니다. 채점하지 않습니다.")
    arranged = arrange(rankings, questions)
    if set(arranged) != set(conditions["methods"]):
        raise EvaluateError(
            f"순위가 있는 방법({', '.join(sorted(arranged))})과 설정을 적은 방법"
            f"({', '.join(sorted(conditions['methods']))})이 다릅니다."
        )
    if split_of(name) == "test" and set(arranged) != set(TEST_METHODS):
        raise EvaluateError(f"시험은 {', '.join(TEST_METHODS)}만 잽니다. 이 실행의 방법은 {', '.join(arranged)}입니다.")
    run = Run(name, conditions, questions, arranged, _by_answer(questions, overlaps))
    _confirm_laws(run)
    return run


def _by_answer(
    questions: Sequence[SearchQuestion], overlaps: Iterable[Overlap]
) -> dict[tuple[str, ArticleKey], Overlap]:
    """(문항, 정답 조문)마다의 겹침. 정답 조문마다 꼭 한 줄이어야 한다."""
    found: dict[tuple[str, ArticleKey], Overlap] = {}
    for overlap in overlaps:
        key = (overlap.question_id, overlap.article)
        if key in found:
            raise EvaluateError(f"낱말이 겹치는 정도가 같은 정답 조문에 두 번 있습니다: {overlap.question_id}")
        found[key] = overlap
    wanted = {(question.id, answer) for question in questions for answer in question.answers}
    if found.keys() != wanted:
        strange = sorted({question_id for question_id, _ in found.keys() ^ wanted})
        raise EvaluateError(
            f"낱말이 겹치는 정도가 정답 조문과 맞지 않는 문항이 {len(strange)}개 있습니다: {', '.join(strange[:5])}"
        )
    return found


def _confirm_laws(run: Run) -> None:
    """정답과 순위의 조문이 모두 검색한 법령의 것인지. 정답의 법령을 검색하지 않았으면 찾을 수 없는 문항을 잰 것이다."""
    laws = run.laws
    for question in run.questions:
        for answer in question.answers:
            if answer.law_id not in laws:
                raise EvaluateError(f"정답 조문의 법령을 검색하지 않았습니다: {question.id}의 법령ID {answer.law_id}")
    for method, rankings in run.rankings.items():
        for ranking in rankings:
            for found in ranking.ranked:
                if found.article.law_id not in laws:
                    raise EvaluateError(
                        f"{method}의 순위에 검색한 법령이 아닌 것이 있습니다: "
                        f"{ranking.question_id}의 법령ID {found.article.law_id}"
                    )
