"""틀마다 값을 뽑아 문항 하나를 만들고, dev와 시험으로 나눈다.

버리는 규칙은 settle() 한 곳에 있다. 하나라도 걸리면 그 값을 버리고 같은 틀에서 다시 뽑는다. 규칙은 나온 질문이
쉬운지 어려운지를 보지 않는다. 정답이 하나로 정해지는지, 틀이 잡으려는 실수가 드러나는지만 본다.
"""

from __future__ import annotations

import json
import random
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_HALF_EVEN, ROUND_HALF_UP, Decimal
from itertools import pairwise
from pathlib import Path
from typing import Any

import psycopg

from .. import scope
from ..answer import Status
from ..errors import QuestionSetError
from ..prompt import load_prompt
from ..report import KST
from ..sqltool import Cell, SqlResult, SqlTool
from . import BUILD_RECORD, SET_VERSION, SPLITS, questions_path
from .compare import same_table
from .draft import CATEGORIES, ZERO_IS_ANSWER, Draft, Template
from .draw import Draw, Pool, Rejected
from .spec import Column, Question, dump_questions
from .sql import ALL, CANCELLED, LIVE, count
from .templates import TEMPLATES

MAX_ROWS = 12
# 실제 데이터에서 여덟 벌을 만들어 보니 한 틀에서 가장 많이 버린 것이 104번이었다(A05, 2026-12-22). 여기에 닿으면
# 틀이나 데이터가 잘못된 것이다.
MAX_ATTEMPTS = 1_000


@dataclass(frozen=True)
class Drawn:
    """만든 문항과, 그 값이 나올 때까지 버린 사유의 수."""

    question: Question
    rejected: Counter[str]


def run_sql(tool: SqlTool, sql: str) -> SqlResult:
    """에이전트와 같은 도구(읽기 전용 계정, 5초, 50행)로 돌린다. 오류나 잘린 결과는 틀의 잘못이라 멈춘다."""
    result = tool.run(sql)
    if result.error is not None:
        raise QuestionSetError(f"SQL이 오류를 냈습니다: {result.error}\n{sql}")
    if result.truncated:
        raise QuestionSetError(f"SQL의 결과가 도구의 행 수 제한을 넘었습니다.\n{sql}")
    return result


def tied(column: Column, a: Cell, b: Cell) -> bool:
    """질문이 정한 자릿수로 적으면 같은 값이 되는지. 그러면 답의 표에서 어느 쪽이 앞인지 가릴 수 없다."""
    unit = Decimal(1).scaleb(-(column.digits or 0))
    return any(
        Decimal(str(a)).quantize(unit, mode) == Decimal(str(b)).quantize(unit, mode)
        for mode in (ROUND_HALF_UP, ROUND_HALF_EVEN)
    )


def settle(template: Template, draft: Draft, pool: Pool, tool: SqlTool) -> Question:
    """버리는 규칙을 걸고, 모두 지나면 정답을 붙인 문항을 돌려준다. 걸리면 Rejected를 낸다."""
    columns: tuple[Column, ...] = ()
    rows: tuple[tuple[Cell, ...], ...] = ()
    same_with_cancelled: bool | None = None
    if draft.sql is not None:
        for meaning, query in draft.needs:
            if pool.number(query) == 0:
                raise Rejected(f"갖춰야 할 조건이 없음({meaning})")
        if draft.base is not None and pool.number(draft.base) < draft.min_base:
            raise Rejected("평균·중앙값·비율의 바탕이 된 거래가 적음")

        gold = run_sql(tool, draft.sql)
        rows = gold.rows
        columns = tuple(
            Column(name, kind, digits) for name, (kind, digits) in zip(gold.columns, draft.columns, strict=True)
        )
        if len(rows) > MAX_ROWS:
            raise Rejected(f"정답이 {MAX_ROWS}행을 넘음")
        if len(rows) != draft.row_count:
            raise Rejected("정답의 행 수가 질문이 말한 것과 다름")
        if any(value is None for row in rows for value in row):
            raise Rejected("정답에 빈 값이 있음")
        # 0이 정답인 문항은 그것을 일부러 묻는 틀(B14)뿐이다. '거래 없음' 문항의 정답 SQL도 0을 센다.
        wants_zero = draft.status is Status.NO_MATCH or ZERO_IS_ANSWER in draft.rules
        if any((value == 0) != wants_zero for row in rows for value in row if not isinstance(value, str)):
            raise Rejected("맞는 거래가 있음" if wants_zero else "정답에 0이 있음")
        if draft.ranking is not None:
            values = [row[-1] for row in run_sql(tool, draft.ranking).rows]
            if any(tied(columns[-1], a, b) for a, b in pairwise(values)):
                raise Rejected("순위에 동률이 있음")
        for trap in draft.traps:
            if same_table(columns, rows, run_sql(tool, trap.sql).rows):
                raise Rejected(f"함정 SQL의 답이 정답과 같음({trap.mistake})")
        if LIVE in draft.sql:
            same_with_cancelled = same_table(columns, rows, run_sql(tool, draft.sql.replace(LIVE, ALL)).rows)
    return Question(
        id=template.id,
        category=template.category,
        aim=template.aim,
        question=draft.question,
        status=draft.status,
        sql=draft.sql,
        columns=columns,
        rows=rows,
        rules=draft.rules,
        traps=tuple(draft.traps),
        same_with_cancelled=same_with_cancelled,
    )


def draw_question(template: Template, seed: str, pool: Pool, tool: SqlTool) -> Drawn:
    """버리는 규칙을 지나는 값이 나올 때까지 뽑는다."""
    rejected: Counter[str] = Counter()
    for attempt in range(MAX_ATTEMPTS):
        try:
            draft = template.fill(Draw(pool, seed, template.id, attempt))
            return Drawn(settle(template, draft, pool, tool), rejected)
        except Rejected as reason:
            rejected[str(reason)] += 1
    raise QuestionSetError(f"{template.id}: {MAX_ATTEMPTS}번을 뽑아도 쓸 값이 없습니다. 버린 사유: {dict(rejected)}")


def dev_ids(seed: str) -> frozenset[str]:
    """dev에 넣을 틀의 번호 24개. 나머지 60개가 시험이다.

    범주마다 넷을 뽑는다. 여섯째 범주는 '범위 밖'(F01 ~ F07)과 '해당 거래 없음'(F08 ~ F14)에서 둘씩 뽑는다.
    """
    ids = sorted(TEMPLATES)
    groups = {letter: ([i for i in ids if i[0] == letter], 4) for letter in CATEGORIES if letter != "F"}
    groups["F-범위 밖"] = ([i for i in ids if "F01" <= i <= "F07"], 2)
    groups["F-거래 없음"] = ([i for i in ids if "F08" <= i <= "F14"], 2)
    chosen = set()
    for name, (left, wanted) in groups.items():
        # draw.py와 같은 까닭으로 random()만 쓴다.
        generator = random.Random(f"{seed}/split/{name}")
        for _ in range(wanted):
            chosen.add(left.pop(int(generator.random() * len(left))))
    return frozenset(chosen)


def build_set(conn: psycopg.Connection, seed: str) -> list[Drawn]:
    """틀 84개에서 문항을 하나씩 만든다. conn은 읽기 전용 계정의 연결이다."""
    pool, tool = Pool(conn), SqlTool(conn)
    return [draw_question(TEMPLATES[template_id], seed, pool, tool) for template_id in sorted(TEMPLATES)]


def build_record(conn: psycopg.Connection, seed: str, drawn: Sequence[Drawn], *, now: datetime) -> dict[str, Any]:
    """문항을 만든 조건과, 틀마다 버린 횟수와 사유."""
    dev = dev_ids(seed)
    pool = Pool(conn)
    questions = [item.question for item in drawn]
    return {
        "set": SET_VERSION,
        "seed": seed,
        "made_at": now.astimezone(KST).isoformat(timespec="seconds"),
        "prompt_version": load_prompt().version,
        "data": {
            "server": conn.execute("SHOW server_version").fetchone()[0].split()[0],
            "regions": scope.REGION_LABEL,
            "months": f"{scope.FIRST_MONTH} ~ {scope.LAST_MONTH}",
            "fetched_on": scope.FETCHED_ON,
            "trades": pool.number(count(table=ALL)),
            "cancelled": pool.number(count(CANCELLED, table=ALL)),
        },
        "questions": {split: sum((q.id in dev) == (split == "dev") for q in questions) for split in SPLITS},
        "with_sql": sum(q.sql is not None for q in questions),
        "traps": sum(len(q.traps) for q in questions),
        "rejected": sum(item.rejected.total() for item in drawn),
        "draws": {
            item.question.id: {
                "split": "dev" if item.question.id in dev else "test",
                "rejected": dict(sorted(item.rejected.items())),
            }
            for item in drawn
        },
    }


def refuse_overwrite(folder: Path) -> None:
    """문항 파일이 하나라도 이미 있으면 멈춘다."""
    paths = [*(questions_path(folder, split) for split in SPLITS), folder / BUILD_RECORD]
    existing = [path.as_posix() for path in paths if path.exists()]
    if existing:
        raise QuestionSetError(
            f"문항 파일이 이미 있습니다: {', '.join(existing)}. 굳힌 문항은 고치지 않습니다. "
            "아직 커밋하지 않은 것을 다시 만들려면 그 파일들을 지우고 다시 돌리세요."
        )


def write_set(folder: Path, seed: str, drawn: Sequence[Drawn], record: dict[str, Any]) -> None:
    """dev.jsonl, test.jsonl, build.json을 쓴다. 이미 있는 파일은 덮어쓰지 않는다."""
    refuse_overwrite(folder)
    folder.mkdir(parents=True, exist_ok=True)
    dev = dev_ids(seed)
    for split in SPLITS:
        chosen = [item.question for item in drawn if (item.question.id in dev) == (split == "dev")]
        dump_questions(questions_path(folder, split), chosen)
    text = json.dumps(record, ensure_ascii=False, indent=2) + "\n"
    (folder / BUILD_RECORD).write_text(text, encoding="utf-8", newline="\n")
