"""질문 세트의 명령줄. 하는 일은 패키지 설명(__init__.py)에 적었다."""

from __future__ import annotations

import argparse
import logging
import sys
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path

import psycopg

from .. import db, paths, scope
from ..config import load_settings
from ..errors import IngestError, QuestionSetError
from ..logs import configure_logging
from ..report import KST
from ..role import check_agent_role
from ..sqltool import SqlTool
from . import SEEDS, SET_VERSION, SET_VERSIONS, SPLITS, questions_dir, questions_path
from .build import build_records, build_set, refuse_overwrite, write_set
from .check import set_problems
from .review import build_review
from .spec import Question, load_questions

log = logging.getLogger("real_estate_qa_agent")

REVIEW_DIR = Path("data/review")  # 저장소 맨 위에서 읽는다. 세트의 판마다 그 아래 폴더 하나다


def _load_set(folder: Path) -> dict[str, list[Question]]:
    return {split: load_questions(questions_path(folder, split)) for split in SPLITS}


def _build(conn: psycopg.Connection, args: argparse.Namespace) -> None:
    refuse_overwrite(args.dir)  # 다 만든 뒤에 멈추지 않게 먼저 본다
    log.info("seed %s로 %s 세트의 문항을 만듭니다.", args.seed, args.set)
    drawn = build_set(conn, args.seed, args.set)
    records = build_records(conn, args.seed, drawn, now=datetime.now(KST), version=args.set)
    write_set(args.dir, drawn, records)
    log.info(
        "문항 파일을 썼습니다: %s (dev %d문항, 시험 %d문항, 정답 SQL %d개, 함정 SQL %d개, 버린 값 %d번)",
        args.dir.as_posix(),
        records["dev"]["questions"],
        records["test"]["questions"],
        sum(record["with_sql"] for record in records.values()),
        sum(record["traps"] for record in records.values()),
        sum(record["rejected"] for record in records.values()),
    )


def _check(conn: psycopg.Connection, args: argparse.Namespace) -> None:
    questions = [question for split in _load_set(args.dir).values() for question in split]
    problems = set_problems(SqlTool(conn), questions)
    for problem in problems:
        log.error("%s", problem)
    if problems:
        raise QuestionSetError(f"파일과 다른 점이 {len(problems)}개입니다. 이 DB로는 채점하지 않습니다.")
    log.info(
        "%d문항 확인: 정답 SQL %d개의 결과가 모두 파일의 정답과 같고, 함정 SQL %d개의 답은 모두 정답과 다릅니다.",
        len(questions),
        sum(question.sql is not None for question in questions),
        sum(len(question.traps) for question in questions),
    )


def _review(conn: psycopg.Connection, args: argparse.Namespace) -> None:
    tool, now = SqlTool(conn), datetime.now(KST)
    args.out.mkdir(parents=True, exist_ok=True)
    for split, questions in _load_set(args.dir).items():
        path = args.out / f"{split}.md"
        text = build_review(split, questions, tool, now=now, version=args.set)
        path.write_text(text, encoding="utf-8", newline="\n")
        log.info("검수할 파일을 썼습니다: %s (%d문항)", path.as_posix(), len(questions))


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m real_estate_qa_agent.questions",
        description="평가용 질문 세트를 만들고 확인한다. DB만 읽는다. 모델 API와 공공데이터포털에 요청하지 않는다.",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("build", help="문항과 정답을 만들어 파일로 쓴다. 파일이 이미 있으면 멈춘다")
    build.add_argument("--seed", help="난수의 seed (기본은 세트마다 정해 둔 값). 다른 값은 시험용이다")
    check = commands.add_parser("check", help="정답 SQL을 다시 돌려 파일의 정답과 같은지 본다")
    review = commands.add_parser("review", help="사람이 검수할 Markdown을 쓴다")
    review.add_argument("--out", type=Path, help=f"쓸 폴더 (기본 저장소의 {REVIEW_DIR.as_posix()}/<세트의 판>)")
    for command, run in ((build, _build), (check, _check), (review, _review)):
        command.add_argument(
            "--set",
            choices=SET_VERSIONS,
            default=SET_VERSION,
            help=f"세트의 판 (기본 {SET_VERSION}). 앞 판의 문항 파일은 굳힌 것이라 다시 만들지 않는다",
        )
        command.add_argument(
            "--dir", type=Path, help=f"문항 파일 폴더 (기본 저장소의 {questions_dir('<세트의 판>').as_posix()})"
        )
        command.set_defaults(run=run)
    return parser


def _with_defaults(args: argparse.Namespace) -> argparse.Namespace:
    """적어 주지 않은 값을 세트의 판에 맞춰 채운다.

    폴더는 저장소 맨 위에서 구한다(paths.py). 적어 준 경로는 명령을 돌린 폴더에서 읽는다.
    """
    if args.dir is None:
        args.dir = paths.from_root(questions_dir(args.set))
    if args.command == "build" and args.seed is None:
        args.seed = SEEDS[args.set]
    if args.command == "review" and args.out is None:
        args.out = paths.from_root(REVIEW_DIR / args.set)
    return args


def main(argv: Sequence[str] | None = None) -> int:
    args = _with_defaults(_parser().parse_args(argv))
    settings = load_settings()
    configure_logging((settings.agent_db.password, settings.db.password, settings.service_key, settings.model_key))
    try:
        with db.connect(settings.agent_db) as conn:
            db.check_db_locale(conn)
            check_agent_role(conn)
            # 정답은 이 범위의 데이터에서 나온다. 일부만 넣은 DB에서는 만들지도 견주지도 않는다.
            mismatches = scope.scope_mismatches(conn)
            if mismatches:
                raise QuestionSetError(" ".join(mismatches))
            args.run(conn, args)
    except IngestError as exc:
        log.error("%s", exc)
        return 1
    except psycopg.OperationalError as exc:
        log.error(
            "DB에 연결하지 못했습니다. docker compose up -d --wait로 DB를 띄웠는지, "
            "python -m real_estate_qa_agent.role 로 읽기 전용 계정을 만들었는지 확인하세요: %s",
            str(exc).strip(),
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
