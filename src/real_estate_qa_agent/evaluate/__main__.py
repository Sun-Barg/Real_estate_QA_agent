"""평가의 명령줄. 하는 일은 패키지 설명(__init__.py)에 적었다."""

from __future__ import annotations

import argparse
import json
import logging
import ntpath
import re
import sys
from collections.abc import Iterable, Sequence
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import psycopg

from .. import db, paths, records, scope
from ..ask import ModelFactory
from ..config import Settings, load_settings
from ..errors import EvaluateError, IngestError
from ..graph import Agent
from ..logs import configure_logging
from ..meter import Meter
from ..model import DEFAULT_MODEL, build_model, require_key
from ..pricing import price_of
from ..prompt import available_versions, load_prompt
from ..questions import SET_VERSIONS, SPLITS, questions_dir, questions_path
from ..questions.check import set_problems
from ..questions.spec import Question, load_questions
from ..report import KST
from ..role import check_agent_role
from ..sqltool import SqlLimits, SqlTool
from . import REPEATS, SETS, paired, pick
from .causes import causes_path
from .conditions import build_conditions, git_state, open_run, questions_sha256, read_conditions
from .runner import Budget, Job, Record, Runner, make_jobs, remaining
from .selfcheck import selfcheck
from .summary import Graded, add_causes, build_summary, grade_all, grade_line

log = logging.getLogger("real_estate_qa_agent")

GRADES_FILE = "grades.jsonl"
SUMMARY_FILE = "summary.md"
_RUN_NAME = re.compile(r"[a-z0-9][a-z0-9._-]*")
# 평가 실행이 아닌 것이 쓰는 기록 폴더의 이름
_TAKEN_NAMES = (records.ASK_RUN, records.LOST_RUN)
# Anthropic 키의 앞부분. .env의 키가 아닌 다른 키가 섞여도 알아보려는 것이다.
_KEY_SHAPE = re.compile(r"sk-ant-[A-Za-z0-9_-]{4}")


def _questions_file(set_name: str) -> Path:
    """세트 하나(SETS의 이름)의 문항이 든 파일."""
    version, split = SETS[set_name]
    return questions_path(paths.from_root(questions_dir(version)), split)


def _confirm_answers(tool: SqlTool, questions: Sequence[Question]) -> None:
    """정답 SQL의 결과가 지금 DB에서도 파일의 정답과 같은지. 다르면 멈춘다."""
    problems = set_problems(tool, questions)
    if problems:
        raise EvaluateError(
            f"문항 파일과 DB가 다른 점이 {len(problems)}개입니다. 이 DB로는 돌리지도 채점하지도 않습니다. "
            + " ".join(problems)
        )


def _confirm_grader(tool: SqlTool, questions: Sequence[Question]) -> None:
    """가짜 답 시험. 하나라도 어긋나면 멈춘다."""
    counts, problems = selfcheck(questions, tool)
    if problems:
        raise EvaluateError(f"가짜 답 시험에서 어긋난 것이 {len(problems)}개입니다. " + " ".join(problems))
    log.info(
        "가짜 답 시험을 지났습니다. 정답 %d번은 모두 맞고, 나머지는 모두 틀리다고 채점했습니다(%s).",
        counts.pop("정답"),
        ", ".join(f"{name} {number}번" for name, number in counts.items()),
    )


def _check(args: argparse.Namespace, settings: Settings, conn: psycopg.Connection) -> int:
    tool = SqlTool(conn)
    for version in SET_VERSIONS:
        folder = paths.from_root(questions_dir(version))
        questions = [q for split in SPLITS for q in load_questions(questions_path(folder, split))]
        _confirm_answers(tool, questions)
        log.info("%s 세트: %d문항의 정답 SQL이 이 DB에서도 파일의 정답을 냅니다.", version, len(questions))
        _confirm_grader(tool, questions)
    return 0


def _run(args: argparse.Namespace, settings: Settings, conn: psycopg.Connection) -> int:
    path = _questions_file(args.set)
    questions = pick(args.set, load_questions(path))
    repeats = args.repeats or REPEATS[args.set]
    limits, folder = SqlLimits(), paths.runs_dir() / args.name
    prompt = load_prompt(args.prompt_version)
    conditions = build_conditions(
        set_name=args.set,
        questions_file=path,
        questions=questions,
        repeats=repeats,
        model=args.model,
        limits=limits,
        prompt=prompt,
        server=conn.execute("SHOW server_version").fetchone()[0].split()[0],
        now=datetime.now(KST),
    )
    open_run(folder, conditions)
    tool, jobs = SqlTool(conn, limits), make_jobs(questions, repeats)
    budget = Budget(root=paths.runs_dir(), folder=folder, run_limit=args.max_usd)
    fresh, failed_once = remaining(jobs, records.read_records(folder / records.RECORDS_FILE))
    spent, total = budget.spent()
    # 판을 잘못 고른 채 돈을 쓰지 않게, 모델을 부르기 전에 어느 판인지 알린다.
    log.info("시스템 프롬프트는 판 %d입니다(해시 %s).", prompt.version, prompt.sha256[:12])
    log.info(
        "실행 %s: %s 세트 %d문항 × %d회 = %d번, 남은 것 %d번. 쓴 돈은 이 실행 %.2f/%s달러, %s %.2f/%s달러.",
        args.name,
        args.set,
        len(questions),
        repeats,
        len(jobs),
        len(fresh) + len(failed_once),
        spent,
        args.max_usd,
        records.TOTAL_NAME,
        total,
        records.TOTAL_LIMIT_USD,
    )
    if fresh or failed_once:
        _confirm_answers(tool, questions)
        _confirm_grader(tool, questions)
        meter = Meter(args.model_factory(settings.model_key, limits=limits, model=args.model), args.model)
        # 이어 하는 사이에 커밋이 바뀔 수 있어(dev) 기록마다 적는다.
        stamp = {name: conditions["noted"][name] for name in ("commit", "uncommitted")}
        secrets = (settings.model_key, settings.service_key)
        stopped = Runner(Agent(meter, tool, prompt), meter, jobs, budget, stamp=stamp, secrets=secrets).run()
        if stopped:
            log.error(
                "멈췄습니다: %s. 까닭을 없앤 뒤 같은 명령을 다시 돌리면 남은 것부터 잇습니다"
                "(상한에 닿았으면 --max-usd를 올립니다).",
                stopped,
            )
            return 1
    log.info("다 돌렸습니다. 채점: uv run python -m real_estate_qa_agent.evaluate grade %s", args.name)
    return 0


def _read_run(name: str, conn: psycopg.Connection) -> tuple[dict[str, Any], list[Job], list[Record], list[Graded]]:
    """실행 하나의 조건 파일, 돌릴 일, 기록, 채점 결과. 문항 파일이나 DB가 그때와 다르면 채점하지 않고 멈춘다."""
    folder = paths.runs_dir() / name
    conditions = read_conditions(folder)
    same = conditions["same"]
    path = _questions_file(same["set"])
    if questions_sha256(path) != same["questions_sha256"]:
        raise EvaluateError(f"{path.as_posix()}이(가) 이 실행을 시작할 때의 파일과 다릅니다. 채점하지 않습니다.")
    found = records.read_records(folder / records.RECORDS_FILE)
    if not found:
        raise EvaluateError(f"{name}에는 채점할 기록이 없습니다.")
    questions = pick(same["set"], load_questions(path))
    # 답에 적힌 SQL은 그 실행이 쓴 제한으로 다시 돌린다.
    tool, jobs = SqlTool(conn, SqlLimits(**same["sql_limits"])), make_jobs(questions, same["repeats"])
    _confirm_answers(tool, questions)
    return conditions, jobs, found, add_causes(grade_all(jobs, found, tool.run), causes_path(name))


def _refuse_keys(texts: Iterable[str], settings: Settings) -> None:
    """쓰려는 글에 인증키나 그 모양의 글이 있으면 멈춘다."""
    for text in texts:
        if any(key in text for key in (settings.model_key, settings.service_key) if key) or _KEY_SHAPE.search(text):
            raise EvaluateError("채점 결과에 인증키나 그 모양의 글이 들어 있습니다. 쓰지 않고 멈춥니다.")


def _plans() -> list[tuple[str, int]]:
    """요약의 비용 어림에 보일 실행들: 시범을 뺀 세트마다 (이름, 문항 수 × 기본 회차)."""
    plans = []
    for name in SETS:
        if name != "pilot":
            number = len(pick(name, load_questions(_questions_file(name))))
            plans.append((f"{name} 세트 {number}문항 × {REPEATS[name]}회", number * REPEATS[name]))
    return plans


def _grade(args: argparse.Namespace, settings: Settings, conn: psycopg.Connection) -> int:
    folder = paths.runs_dir() / args.name
    conditions, jobs, found, graded = _read_run(args.name, conn)
    grades = "".join(json.dumps(grade_line(item), ensure_ascii=False) + "\n" for item in graded)
    summary = build_summary(
        args.name,
        conditions,
        jobs,
        found,
        graded,
        # 채점하는 코드가 어느 커밋의 것인지 적으려는 것이다. 앞서 쓴 채점 결과와 원인 파일은 코드가 아니다.
        graded_at=git_state(outside="results"),
        spent_total=records.spent_usd(paths.runs_dir()),
        total_limit=records.TOTAL_LIMIT_USD,
        now=datetime.now(KST),
        without=args.without,
        plans=_plans(),
    )
    _refuse_keys((grades, summary), settings)
    targets = [(folder / GRADES_FILE, folder / SUMMARY_FILE)]
    if args.out is not None:
        args.out.mkdir(parents=True, exist_ok=True)
        targets.append((args.out / f"{args.name}_{GRADES_FILE}", args.out / f"{args.name}_{SUMMARY_FILE}"))
    for grades_path, summary_path in targets:
        # UTF-8로 쓸 수 없는 글자가 답에 있어도 멈추지 않게 기록과 같은 방식으로 쓴다(records.append_record).
        grades_path.write_text(grades, encoding="utf-8", errors="backslashreplace", newline="\n")
        summary_path.write_text(summary, encoding="utf-8", errors="backslashreplace", newline="\n")
        log.info("채점 결과를 썼습니다: %s, %s", summary_path.as_posix(), grades_path.as_posix())
    if not graded:
        log.info("시도로 센 기록이 없어 채점한 것이 없습니다. 요약에는 실행을 멈춘 까닭과 쓴 돈만 적었습니다.")
        return 0
    counted = [item for item in graded if item.counted]
    log.info("%d번을 채점해 %d번 맞았습니다.", len(counted), sum(item.grade.correct for item in counted))
    return 0


def _compare(args: argparse.Namespace, settings: Settings, conn: psycopg.Connection) -> int:
    """두 실행을 지금의 채점기로 다시 채점해 문항끼리 견준다. 둘 다 끝난 실행이어야 한다."""
    names = (args.base, args.new)
    if args.base == args.new:
        raise EvaluateError("같은 실행을 두 번 적었습니다. 기준 실행과 새 실행의 이름을 차례로 적습니다.")
    sames, graded = [], []
    for name in names:
        conditions, jobs, found, grades = _read_run(name, conn)
        left = sum(len(some) for some in remaining(jobs, found))
        if left:
            raise EvaluateError(f"{name}은(는) 아직 {left}번이 남은 실행입니다. 두 실행을 모두 끝낸 뒤에 견줍니다.")
        sames.append(conditions["same"])
        graded.append(grades)
    refusal = paired.cannot_pair(sames[0], sames[1])
    if refusal is not None:
        raise EvaluateError(refusal)
    text = paired.build_comparison(
        names,
        (sames[0], sames[1]),
        (graded[0], graded[1]),
        graded_at=git_state(outside="results"),
        now=datetime.now(KST),
    )
    _refuse_keys((text,), settings)
    targets = [paths.runs_dir() / args.new / f"compare_{args.base}.md"]
    if args.out is not None:
        args.out.mkdir(parents=True, exist_ok=True)
        targets.append(args.out / f"{args.new}_compare_{args.base}.md")
    for path in targets:
        path.write_text(text, encoding="utf-8", errors="backslashreplace", newline="\n")
        log.info("두 실행을 견준 글을 썼습니다: %s", path.as_posix())
    return 0


def _run_name(text: str) -> str:
    """실행 이름은 기록 폴더의 이름이 된다. 다른 것이 쓰는 폴더나 Windows에서 다른 이름이 되는 폴더는 받지 않는다.

    - ask와 lost는 ask의 기록과, 깨져서 뺀 줄에 쓴 돈을 적는 폴더다. 그 이름으로 돌리면 기록이 섞인다.
    - Windows는 con, prn, aux, nul, com1 ~ com9, lpt1 ~ lpt9를 장치 이름으로 쓴다(nul.1처럼 점 뒤에 무엇을 붙여도
      같다). 점으로 끝나는 이름은 점을 떼고 만들어서 dev.와 dev가 한 폴더가 된다. 다른 운영체제에서도 똑같이 막아
      같은 이름이 어디서나 같은 폴더를 가리키게 한다. 판별은 표준 라이브러리의 ntpath.isreserved(Python 3.13)가 한다.
    """
    if not _RUN_NAME.fullmatch(text) or text in _TAKEN_NAMES or ntpath.isreserved(text):
        raise argparse.ArgumentTypeError(
            "실행 이름은 소문자, 숫자, 점, 밑줄, 붙임표로 적습니다. "
            f"{', '.join(_TAKEN_NAMES)}, Windows의 장치 이름(con, nul, com1 등), 점으로 끝나는 이름은 쓸 수 없습니다: {text!r}"
        )
    return text


def _dollars(text: str) -> Decimal:
    try:
        value = Decimal(text)
    except InvalidOperation:
        value = Decimal("NaN")
    if not value.is_finite() or value <= 0:
        raise argparse.ArgumentTypeError(f"0보다 큰 달러 금액을 적습니다: {text!r}")
    return value


def _count(text: str) -> int:
    if not text.isdecimal() or int(text) < 1:
        raise argparse.ArgumentTypeError(f"1 이상의 정수를 적습니다: {text!r}")
    return int(text)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m real_estate_qa_agent.evaluate",
        description="평가용 질문 세트로 에이전트를 돌리고 채점한다. run만 Claude API를 부르고 요금이 나온다.",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("check", help="가짜 답으로 실행기와 채점기를 끝까지 돌려 본다. 요금 없음")
    run = commands.add_parser("run", help="세트를 돌리고 기록한다. Claude API를 부르고 요금이 나온다")
    run.add_argument("name", type=_run_name, help="실행 이름. 같은 이름으로 다시 돌리면 남은 것부터 잇는다")
    run.add_argument(
        "--set",
        choices=SETS,
        required=True,
        help=f"{SET_VERSIONS[-1]}의 문항은 pilot(dev에서 종류마다 하나), dev, test이고 v0.2의 문항은 v0.2-dev, v0.2-test다",
    )
    run.add_argument(
        "--max-usd", type=_dollars, required=True, help="이 실행에 쓸 돈의 상한(달러). 이어 할 때는 앞에 쓴 돈까지 센다"
    )
    defaults = ", ".join(f"{name} {number}" for name, number in REPEATS.items())
    run.add_argument("--repeats", type=_count, help=f"문항마다 돌릴 횟수 (기본 {defaults})")
    run.add_argument("--model", default=DEFAULT_MODEL, help=f"모델 이름 (기본 {DEFAULT_MODEL})")
    run.add_argument(
        "--prompt-version",
        type=int,
        choices=available_versions(),
        help="시스템 프롬프트의 판 (적지 않으면 가장 새 판). 이어 할 때는 처음과 같은 판을 적는다",
    )
    grade = commands.add_parser("grade", help="기록을 채점하고 요약을 쓴다. 요금 없음")
    grade.add_argument("name", type=_run_name, help="채점할 실행의 이름")
    grade.add_argument("--out", type=Path, help="결과를 이 폴더에도 쓴다(저장소에 올릴 시험 세트의 결과)")
    grade.add_argument(
        "--without",
        nargs="+",
        default=(),
        metavar="문항",
        help="요약에 이 문항들을 뺀 숫자도 함께 적는다. 문항 번호를 띄어 적는다. 채점 결과의 줄은 그대로다",
    )
    compare = commands.add_parser("compare", help="끝난 두 실행을 문항끼리 견준다(부호 검정과 부트스트랩). 요금 없음")
    compare.add_argument("base", type=_run_name, help="기준 실행의 이름(고치기 전의 프롬프트로 돌린 것)")
    compare.add_argument("new", type=_run_name, help="새 실행의 이름(고친 프롬프트로 돌린 것)")
    compare.add_argument("--out", type=Path, help="견준 글을 이 폴더에도 쓴다(저장소에 올릴 시험 세트의 결과)")
    for command, function in ((check, _check), (run, _run), (grade, _grade), (compare, _compare)):
        command.set_defaults(function=function)
    return parser


def main(argv: Sequence[str] | None = None, *, model_factory: ModelFactory | None = None) -> int:
    """model_factory는 테스트가 가짜 모델을 끼울 때만 준다(build_model과 같은 인자를 받는다)."""
    args = _parser().parse_args(argv)
    args.model_factory = model_factory or build_model
    settings = load_settings()
    configure_logging((settings.model_key, settings.agent_db.password, settings.db.password, settings.service_key))
    try:
        if args.command == "run":
            require_key(settings.model_key)
            price_of(args.model)
        with db.connect(settings.agent_db) as conn:
            db.check_db_locale(conn)
            check_agent_role(conn)
            mismatches = scope.scope_mismatches(conn)
            if mismatches:
                raise EvaluateError(" ".join(mismatches))
            return args.function(args, settings, conn)
    except IngestError as exc:
        log.error("%s", exc)
        return 1
    except psycopg.OperationalError as exc:
        log.error(
            "DB에 연결하지 못했거나 연결이 끊겼습니다. docker compose up -d --wait로 DB를 띄웠는지, "
            "python -m real_estate_qa_agent.role 로 읽기 전용 계정을 만들었는지 확인하세요: %s",
            str(exc).strip(),
        )
        return 1


if __name__ == "__main__":
    sys.exit(main())
