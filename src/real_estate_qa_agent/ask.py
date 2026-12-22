"""명령줄: 질문 하나에 답 하나(v0.2 결정 12).

    uv run python -m real_estate_qa_agent.ask "2024년 강남구 아파트 매매는 몇 건인가요?"
    uv run python -m real_estate_qa_agent.ask --trace "..."   # 실행한 SQL과 쓴 토큰도 보인다

이 명령은 Claude API를 부른다. 요금이 나오고, .env의 ANTHROPIC_API_KEY가 필요하다. 질문과 SQL 결과가
Anthropic의 API로 나간다. 공공데이터포털에는 요청하지 않는다.

모델을 부르기 전에 확인하는 것(하나라도 어긋나면 부르지 않고 멈춘다):

- 모델 키가 있다.
- DB의 글자 정렬 규칙이 정한 것(내장 C.UTF-8)이다.
- 접속한 계정이 세 표의 SELECT만 가진 읽기 전용 계정이다(role.check_agent_role).

DB에 든 거래의 범위가 답 끝의 안내와 다르면 경고만 하고 계속한다(한 구, 한 달만 넣어 본 DB에서도 돌려 볼 수
있게). 앞 질문을 기억하지 않는다. 답 끝의 출처와 안내는 코드가 붙인다(answer.footer).
"""

from __future__ import annotations

import argparse
import logging
import sys
from collections.abc import Callable, Sequence
from typing import Any

import psycopg
from langgraph.errors import GraphRecursionError

from . import db, scope
from .answer import render_answer
from .config import load_settings
from .errors import AgentSetupError, IngestError
from .graph import OUTCOME_LABELS, Agent, AgentRun, Outcome
from .logs import configure_logging, redact
from .model import DEFAULT_MODEL, ChatModel, build_model
from .role import check_agent_role
from .sqltool import SqlLimits, SqlTool

log = logging.getLogger("real_estate_qa_agent")

# 질문 글자 수의 상한. 붙여 넣은 긴 글이 그대로 요금이 되는 것을 막는다.
MAX_QUESTION_CHARS = 1_000

ModelFactory = Callable[..., ChatModel]


def render_run(run: AgentRun, *, trace: bool = False) -> str:
    """실행 하나를 화면에 보일 글로 만든다. 답이 아니면 끝난 사유를 보인다."""
    lines = []
    if trace:
        for number, result in enumerate(run.sql_results, start=1):
            state = f"오류: {result.error}" if result.error else f"{len(result.rows)}행"
            if result.truncated:
                state += "(잘림)"
            lines += [f"-- SQL {number} ({result.elapsed_s:.2f}초, {state})", result.query.strip(), ""]
    if run.outcome is Outcome.ANSWER and run.answer is not None:
        lines.append(render_answer(run.answer))
    else:
        lines.append(f"[{OUTCOME_LABELS[run.outcome]}] 답을 내지 못했습니다. {run.detail}")
    if trace:
        usage = run.usage
        lines += [
            "",
            f"-- 모델 {run.model}, 프롬프트 판 {run.prompt_version}, 요청 {usage.requests}번, "
            f"SQL {len(run.sql_results)}번, {run.elapsed_s:.1f}초",
            f"-- 토큰: 입력 {usage.input_tokens}, 캐시에 씀 {usage.cache_creation_input_tokens}, "
            f"캐시에서 읽음 {usage.cache_read_input_tokens}, 출력 {usage.output_tokens}",
        ]
    return "\n".join(lines)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m real_estate_qa_agent.ask",
        description=(
            "서울 아파트 매매 실거래가 DB에 질문 하나를 묻는다. Claude API를 부르므로 요금이 나오고 "
            "ANTHROPIC_API_KEY가 필요하다."
        ),
    )
    parser.add_argument("question", help="질문 하나(따옴표로 묶는다)")
    parser.add_argument("--model", default=DEFAULT_MODEL, help=f"모델 이름 (기본 {DEFAULT_MODEL})")
    parser.add_argument("--trace", action="store_true", help="실행한 SQL과 쓴 토큰을 함께 보인다")
    return parser


def main(argv: Sequence[str] | None = None, *, model_factory: ModelFactory | None = None) -> int:
    """model_factory는 테스트가 가짜 모델을 끼울 때만 준다(build_model과 같은 인자를 받는다)."""
    args = _parser().parse_args(argv)
    settings = load_settings()
    secrets = (settings.model_key, settings.agent_db.password, settings.db.password, settings.service_key)
    configure_logging(secrets)
    # Windows에서 출력이 파일이나 파이프로 가면 cp949로 쓸 수 없는 글자에서 멈춘다. 그런 글자만 바꿔 쓴다.
    stdout: Any = sys.stdout
    if hasattr(stdout, "reconfigure"):
        stdout.reconfigure(errors="backslashreplace")

    question = args.question.strip()
    try:
        if not question:
            raise AgentSetupError("질문이 비어 있습니다.")
        if len(question) > MAX_QUESTION_CHARS:
            raise AgentSetupError(f"질문이 {len(question)}자입니다. {MAX_QUESTION_CHARS}자까지 받습니다.")
        if not settings.model_key:
            raise AgentSetupError("ANTHROPIC_API_KEY가 없습니다. .env에 적어 주세요.")
        with db.connect(settings.agent_db) as conn:
            db.check_db_locale(conn)
            check_agent_role(conn)
            for mismatch in scope.scope_mismatches(conn):
                log.warning("DB의 범위가 답 끝의 안내와 다릅니다. %s", mismatch)
            limits = SqlLimits()
            model = (model_factory or build_model)(settings.model_key, limits=limits, model=args.model)
            run = Agent(model, SqlTool(conn, limits)).ask(question)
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
    except GraphRecursionError as exc:
        log.error("그래프가 정한 단계 수를 넘었습니다. 호출 수를 세는 코드의 버그입니다: %s", exc)
        return 1
    # 답과 오류 글에 모델 키가 섞여 나올 일은 없어야 하지만 한 번 더 가린다. DB 비밀번호는 여기서 가리지 않는다.
    # 짧은 비밀번호가 답의 숫자나 글자와 우연히 같으면 답이 ***로 바뀌어 보이기 때문이다.
    print(redact(render_run(run, trace=args.trace), [settings.model_key]))
    return 0 if run.outcome is Outcome.ANSWER else 1


if __name__ == "__main__":
    sys.exit(main())
