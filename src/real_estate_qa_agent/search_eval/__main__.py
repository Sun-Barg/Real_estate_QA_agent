"""법령 검색을 채점하는 명령줄. DB와 네트워크를 쓰지 않고 요금이 없다.

    uv run python -m real_estate_qa_agent.search_eval check test   가짜 순위로 채점기를 확인한다
    uv run python -m real_estate_qa_agent.search_eval grade test   실행 하나를 채점하고 요약을 쓴다

grade는 results/<판>/의 <실행 이름>_conditions.json, _rankings.jsonl, _overlaps.jsonl을 읽고, 같은 폴더에
<실행 이름>_grades.jsonl과 _summary.md를 쓴다. 같은 순위를 다시 채점하면 덮어쓴다(순위는 덮어쓰지 않는다).
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from collections.abc import Sequence
from datetime import datetime

from ..config import load_settings
from ..errors import EvaluateError, IngestError
from ..evaluate.conditions import git_state
from ..logs import configure_logging
from ..report import KST
from ..search_questions import SPLITS, questions_path
from ..search_questions.spec import SearchQuestion, load_questions
from . import method_name
from .metrics import MAIN_CUTOFF, grade_all, mean_recall
from .runs import GRADES, SUMMARY, read_run, run_file
from .selfcheck import selfcheck
from .summary import build_summary, grade_line, percent

log = logging.getLogger("real_estate_qa_agent")


def _confirm_grader(questions: Sequence[SearchQuestion]) -> None:
    """가짜 순위 시험. 하나라도 어긋나면 멈춘다."""
    problems = selfcheck(questions)
    if problems:
        raise EvaluateError(f"가짜 순위 시험에서 어긋난 것이 {len(problems)}개입니다. " + " ".join(problems))
    log.info("가짜 순위 시험을 지났습니다(%d문항).", len(questions))


def _check(args: argparse.Namespace) -> int:
    _confirm_grader(load_questions(questions_path(args.split)))
    return 0


def _grade(args: argparse.Namespace) -> int:
    run = read_run(args.name)
    _confirm_grader(run.questions)
    graded = grade_all(run.questions, run.rankings)
    lines = [grade_line(method, item) for method, ours in graded.items() for item in ours]
    summary = build_summary(run, graded, graded_at=git_state(outside="results"), now=datetime.now(KST))
    grades_path, summary_path = run_file(args.name, GRADES), run_file(args.name, SUMMARY)
    text = "".join(json.dumps(line, ensure_ascii=False) + "\n" for line in lines)
    grades_path.write_text(text, encoding="utf-8", newline="\n")
    summary_path.write_text(summary, encoding="utf-8", newline="\n")
    log.info("채점 결과를 썼습니다: %s, %s", summary_path.as_posix(), grades_path.as_posix())
    scores = ", ".join(f"{method_name(method)} {percent(mean_recall(ours))}" for method, ours in graded.items())
    log.info("recall@%d: %s", MAIN_CUTOFF, scores)
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m real_estate_qa_agent.search_eval",
        description="법령 검색의 순위를 채점한다. DB와 네트워크를 쓰지 않고 요금이 없다.",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("check", help="답을 아는 가짜 순위로 채점기를 확인한다")
    check.add_argument("split", choices=SPLITS, help="가짜 순위를 만들 질문 파일")
    check.set_defaults(function=_check)
    grade = commands.add_parser("grade", help="실행 하나를 채점하고 요약을 쓴다")
    grade.add_argument("name", help="실행 이름. dev나 test로 시작한다")
    grade.set_defaults(function=_grade)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    configure_logging(load_settings().secrets())
    try:
        return args.function(args)
    except IngestError as exc:
        log.error("%s", exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())
