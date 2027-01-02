"""실행기: 문항을 하나씩 돌리고 기록한다(결정 7, 10과 2026-12-22에 정한 것 3, 4, 5).

    1회차에 모든 문항을 파일 순서로 한 번씩 ─▶ 2회차 ─▶ ... ─▶ 끝에 '오류'로 끝난 것만 한 번 더

- 문항을 시작하기 전에 쓴 돈을 센다. 상한까지 1달러가 남지 않았으면 시작하지 않는다(records.budget_refusal).
- 문항이 끝나면 바로 기록 한 줄을 쓴다. 도중에 끊긴 문항도 그때까지 쓴 돈과 함께 쓴다.
- 뒤의 문항도 같은 오류가 날 상황이면 실행 전체를 멈춘다(_halt). 이때 걸린 문항은 시도로 세지 않으므로, 원인을 고친
  뒤 같은 명령을 다시 돌리면 그 문항부터 다시 부른다. 쓴 돈은 그대로 센다.
- 그 밖의 오류는 적고 넘어간다. 두 번 모두 오류로 끝난 것을 어떻게 셀지는 채점기가 정한다(grade.py). 두 번째가 요청이
  원인인 오류(HTTP 400)면 틀린 답으로 세고, 나머지는 분모에 넣지 않고 건수만 적는다. 그래서 끝에 한 번 더 돌릴 때의
  400은 '세 번 이어진 오류'로 세지 않는다. 세면 한 문항의 세 회차가 모두 400일 때 실행이 끝나지 않는다.

무엇이 끝났는지는 언제나 기록 파일에서 다시 구한다. 이어 하기가 따로 기억하는 것은 없다.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import psycopg

from ..graph import OUTCOME_LABELS, Agent, AgentRun, Outcome
from ..meter import CallFailure, Meter
from ..questions.spec import Question
from ..records import (
    RECORDS_FILE,
    TOTAL_LIMIT_USD,
    TOTAL_NAME,
    append_record,
    budget_refusal,
    make_record,
    read_records,
    spent_in,
    spent_usd,
)
from ..report import KST
from .grade import REQUEST_ERROR_STATUS

log = logging.getLogger("real_estate_qa_agent")

MAX_ERRORS_IN_A_ROW = 3

Record = dict[str, Any]
Key = tuple[str, int]  # (문항 번호, 회차)


@dataclass(frozen=True)
class Job:
    """문항 하나를 한 회차에 돌리는 일."""

    question: Question
    repeat: int  # 1부터

    @property
    def key(self) -> Key:
        return self.question.id, self.repeat


@dataclass(frozen=True)
class Halt:
    """실행 전체를 멈춘 까닭."""

    why: str
    voids: int = 1  # 이 기록부터 거꾸로 몇 줄을 시도로 세지 않는지


def make_jobs(questions: Sequence[Question], repeats: int) -> list[Job]:
    return [Job(question, repeat) for repeat in range(1, repeats + 1) for question in questions]


def attempts(records: Iterable[Record]) -> dict[Key, list[Record]]:
    """시도로 세는 기록을 (문항, 회차)마다 모은다. 실행 전체를 멈춘 오류에 걸린 것은 뺀다."""
    counted: list[Record] = []
    for record in records:
        counted.append(record)
        if record["halt"] is not None:
            del counted[-record["halt"]["voids"] :]
    found: dict[Key, list[Record]] = {}
    for record in counted:
        found.setdefault((record["question_id"], record["repeat"]), []).append(record)
    return found


def remaining(jobs: Sequence[Job], records: Iterable[Record]) -> tuple[list[Job], list[Job]]:
    """(아직 돌리지 않은 것, 한 번 돌려 '오류'로 끝난 것)"""
    done = attempts(records)
    fresh = [job for job in jobs if job.key not in done]
    failed_once = [
        job for job in jobs if [record["outcome"] for record in done.get(job.key, ())] == [Outcome.ERROR.value]
    ]
    return fresh, failed_once


def fatal(error: CallFailure) -> str | None:
    """뒤의 문항도 같은 오류가 날 오류면 그 까닭. 이 문항만의 오류일 수 있으면 None.

    표시는 2026-12-22에 읽은 공식 문서의 것이고(계약의 지출 한도는 2027-01-02에 읽었다) 실제로 받아 본 것은 없다.
    글로 알아보는 둘은 문구가 바뀌면 놓친다. 그때는 '세 번 이어진 오류'가 멈춘다. 다만 끝에 한 번 더 돌릴 때의 400은
    거기서 세지 않는다(_halt).
    """
    if error.status == 401:
        return "모델 키가 맞지 않습니다(401)"
    if error.status == 402:
        return "결제 정보에 문제가 있습니다(402)"
    if error.status == 403:
        return "모델 키에 권한이 없습니다(403)"
    if error.code == "enforced_spend_limit_reached":
        return "사용 등급의 월 한도에 닿았습니다"
    if error.code == "contract_spend_limit_reached":
        return "계약의 지출 한도에 닿았습니다"
    if error.message.startswith("You have reached your specified"):
        return "Console에서 건 지출 한도에 닿았습니다"
    if "credit balance is too low" in error.message:
        return "크레딧 잔액이 모자랍니다"
    return None


@dataclass(frozen=True)
class Budget:
    """이 실행의 상한과 이 판 전체의 상한. 쓴 돈은 물을 때마다 기록 파일에서 다시 센다."""

    root: Path  # 모든 실행의 폴더가 든 곳
    folder: Path  # 이 실행의 폴더
    run_limit: Decimal

    def spent(self) -> tuple[Decimal, Decimal]:
        """(이 실행에 쓴 돈, 이 판 전체에 쓴 돈)"""
        return spent_in(self.folder / RECORDS_FILE), spent_usd(self.root)

    def refusal(self) -> str | None:
        run, total = self.spent()
        return budget_refusal("이 실행", run, self.run_limit) or budget_refusal(TOTAL_NAME, total, TOTAL_LIMIT_USD)


class Runner:
    """남은 문항을 차례로 돌린다. agent는 meter를 모델로 쓰는 에이전트여야 한다."""

    def __init__(
        self,
        agent: Agent,
        meter: Meter,
        jobs: Sequence[Job],
        budget: Budget,
        *,
        stamp: Mapping[str, Any] | None = None,
        secrets: Sequence[str | None] = (),
        level: int = logging.INFO,
    ) -> None:
        self._agent = agent
        self._meter = meter
        self._jobs = jobs
        self._budget = budget
        self._path = budget.folder / RECORDS_FILE
        self._stamp = dict(stamp or {})  # 기록마다 함께 적을 것(커밋 등)
        self._secrets = secrets
        self._level = level  # 문항마다 찍는 줄의 로그 수준. 가짜 답 시험은 낮춰서 찍지 않는다
        self._errors_in_a_row = 0

    def run(self) -> str | None:
        """남은 것을 모두 돌린다. 다 돌았으면 None, 도중에 멈췄으면 그 까닭을 돌려준다."""
        fresh, _ = remaining(self._jobs, read_records(self._path))
        for number, job in enumerate(fresh, start=1):
            if stopped := self._step(job, attempt=1, place=f"{number}/{len(fresh)}"):
                return stopped
        _, failed_once = remaining(self._jobs, read_records(self._path))
        for number, job in enumerate(failed_once, start=1):
            if stopped := self._step(job, attempt=2, place=f"오류 다시 {number}/{len(failed_once)}"):
                return stopped
        return None

    def _step(self, job: Job, *, attempt: int, place: str) -> str | None:
        """문항 하나. 실행 전체를 멈춰야 하면 그 까닭을 돌려준다."""
        if refusal := self._budget.refusal():
            return refusal
        self._meter.calls = []
        run: AgentRun | None = None
        broken: BaseException | None = None
        started_at, clock = datetime.now(KST), time.perf_counter()
        try:
            run = self._agent.ask(job.question.question)
        except BaseException as exc:  # noqa: BLE001 - 무엇으로 끊겨도 그때까지 쓴 돈을 먼저 적는다
            broken = exc
        halt = self._halt(run, broken, attempt)
        record = {
            **self._stamp,
            "question_id": job.question.id,
            "repeat": job.repeat,
            "attempt": attempt,
            "halt": asdict(halt) if halt else None,
            **make_record(
                job.question.question,
                run,
                self._meter.calls,
                started_at=started_at,
                elapsed_s=time.perf_counter() - clock,
                prompt_version=self._agent.prompt.version,
                prompt_sha256=self._agent.prompt.sha256,
            ),
        }
        append_record(self._path, record, secrets=self._secrets)
        self._tell(job, run, place)
        if broken is not None and not isinstance(broken, (psycopg.Error, KeyboardInterrupt)):
            raise broken  # 코드의 버그다. 감추지 않는다
        return halt.why if halt else None

    def _halt(self, run: AgentRun | None, broken: BaseException | None, attempt: int) -> Halt | None:
        """이 문항 뒤에 실행 전체를 멈춰야 하면 그 까닭."""
        if run is None:
            if isinstance(broken, KeyboardInterrupt):
                return Halt("사람이 멈췄습니다(Ctrl+C)")
            if isinstance(broken, psycopg.Error):
                return Halt(f"DB 연결이 끊겼습니다: {str(broken).strip()}")
            return Halt(f"코드의 오류입니다: {type(broken).__name__}: {broken}")
        if others := self._meter.other_models:
            return Halt(f"요청한 모델은 {self._meter.name}인데 {', '.join(others)}이(가) 답했습니다")
        if run.outcome is not Outcome.ERROR:
            self._errors_in_a_row = 0
            return None
        error = self._meter.calls[-1].error
        if why := fatal(error):
            return Halt(f"{why}: {run.detail}")
        if attempt > 1 and error.status == REQUEST_ERROR_STATUS:
            # 다시 물은 것도 400이면 이 회차는 '요청 오류'로 끝났다(평가 계획의 '세는 규칙'). 이 단계에는 이미 한 번
            # 실패한 것만 모여 있어, 400이 잇달아 나도 바깥의 원인이라고 볼 수 없다. 서버가 답한 것이라 횟수도 처음부터 센다.
            self._errors_in_a_row = 0
            return None
        self._errors_in_a_row += 1
        if self._errors_in_a_row == MAX_ERRORS_IN_A_ROW:
            return Halt(f"오류가 {MAX_ERRORS_IN_A_ROW}번 이어졌습니다: {run.detail}", voids=MAX_ERRORS_IN_A_ROW)
        return None

    def _tell(self, job: Job, run: AgentRun | None, place: str) -> None:
        """화면 한 줄. 문항의 글과 답은 찍지 않는다."""
        run_spent, total = self._budget.spent()
        log.log(
            self._level,
            "[%s] %s %d회차: %s, %.1f초, SQL %d번, %.4f달러 (이 실행 %.2f/%s달러, %s %.2f/%s달러)",
            place,
            job.question.id,
            job.repeat,
            OUTCOME_LABELS[run.outcome] if run else "도중에 끊김",
            sum(call.elapsed_s for call in self._meter.calls),
            len(run.sql_results) if run else 0,
            self._meter.spent_usd,
            run_spent,
            self._budget.run_limit,
            TOTAL_NAME,
            total,
            TOTAL_LIMIT_USD,
        )
