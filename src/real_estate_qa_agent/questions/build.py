"""틀마다 값을 뽑아 문항 하나를 만들고, dev와 시험으로 나눈다.

버리는 규칙은 settle() 한 곳에 있다. 하나라도 걸리면 그 값을 버리고 같은 틀에서 다시 뽑는다. 규칙은 나온 질문이
쉬운지 어려운지를 보지 않는다. 정답이 하나로 정해지는지, 틀이 잡으려는 실수가 드러나는지만 본다. 틀이 일부러 묻는
것(0이 정답인 합계, 거래가 없는 묶음이 든 표, 50행짜리 표)은 틀이 Draft에 적어 그 규칙을 푼다.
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
from . import SET_VERSION, SPLITS, questions_path, record_path
from .compare import same_table
from .draft import ZERO_IS_ANSWER, Draft, Template
from .draw import Draw, Pool, Rejected
from .spec import Column, Question, RowOrder, dump_questions
from .sql import ALL, CANCELLED, LIVE, count
from .templates import templates_of

# 정답 표의 행 수 상한. 틀이 Draft.max_rows로 따로 정하지 않으면 이 값이다.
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


def gives_gold(
    columns: Sequence[Column], gold: Sequence[Sequence[Cell]], rows: Sequence[Sequence[Cell]], *, any_order: bool
) -> bool:
    """이 표를 옮겨 적은 답이 정답과 같다고 채점되는지. SQL의 값 그대로와, 질문이 정한 자릿수로 반올림한 값을 모두 본다.

    답에는 반올림한 값을 적으므로 SQL의 값만 견주면 놓친다. 소수 첫째 자리까지 묻는 문항의 정답이 35.54이고 함정의
    값이 35.47이면 두 값은 다르지만, 함정에 빠진 모델이 적는 35.5는 정답과 같다고 채점된다.
    """
    written = [
        [[_rounded(column, value, mode) for column, value in zip(columns, row, strict=True)] for row in rows]
        for mode in (ROUND_HALF_UP, ROUND_HALF_EVEN)
    ]
    return any(same_table(columns, gold, table, any_order=any_order) for table in (rows, *written))


def _rounded(column: Column, value: Cell, mode: str) -> Cell:
    if column.digits is None or value is None:
        return value
    return float(Decimal(str(value)).quantize(Decimal(1).scaleb(-column.digits), mode))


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
        max_rows = MAX_ROWS if draft.max_rows is None else draft.max_rows
        if len(rows) > max_rows:
            raise Rejected(f"정답이 {max_rows}행을 넘음")
        if len(rows) != draft.row_count:
            raise Rejected("정답의 행 수가 질문이 말한 것과 다름")
        numbers = [value for row in rows for value in row if not isinstance(value, str)]
        if draft.gaps:
            # 거래가 없는 묶음을 행으로 두는 표다. 그런 묶음이 하나도 없으면 틀이 보려는 것이 드러나지 않는다.
            if not any(value is None or value == 0 for value in numbers):
                raise Rejected("거래가 없는 묶음이 없음")
        else:
            if any(value is None for value in numbers):
                raise Rejected("정답에 빈 값이 있음")
            # 0이 정답인 문항은 그것을 일부러 묻는 틀뿐이다. '거래 없음' 문항의 정답 SQL도 0을 센다.
            wants_zero = draft.status is Status.NO_MATCH or ZERO_IS_ANSWER in draft.rules or draft.zero
            if any((value == 0) != wants_zero for value in numbers):
                raise Rejected("맞는 거래가 있음" if wants_zero else "정답에 0이 있음")
        if draft.ranking is not None:
            values = [row[-1] for row in run_sql(tool, draft.ranking).rows]
            if any(tied(columns[-1], a, b) for a, b in pairwise(values)):
                raise Rejected("순위에 동률이 있음")
        for trap in draft.traps:
            wrong = run_sql(tool, trap.sql)
            # 검수 파일(review.py)과 가짜 답 시험(evaluate/selfcheck.py)은 함정의 답을 정답의 열에 맞춰 적는다.
            if len(wrong.columns) != len(columns):
                raise QuestionSetError(
                    f"{template.id}: 함정 SQL의 열이 {len(wrong.columns)}개입니다. 정답처럼 {len(columns)}개여야 "
                    f"합니다({trap.mistake})."
                )
            if gives_gold(columns, rows, wrong.rows, any_order=draft.any_order):
                raise Rejected(f"함정 SQL의 답이 정답과 같음({trap.mistake})")
        if LIVE in draft.sql:
            with_cancelled = run_sql(tool, draft.sql.replace(LIVE, ALL)).rows
            same_with_cancelled = gives_gold(columns, rows, with_cancelled, any_order=draft.any_order)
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
        row_order=RowOrder.ANY if draft.any_order else RowOrder.GIVEN,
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


def dev_groups(version: str) -> dict[str, tuple[list[str], int]]:
    """dev로 뽑을 묶음. 묶음의 이름마다 (틀 번호들, 그 가운데 dev로 뽑을 수)다. 뽑히지 않은 틀이 시험이다.

    v0.2(dev 24, 시험 60): 범주마다 넷을 뽑는다. 여섯째 범주는 '범위 밖'(F01 ~ F07)과 '해당 거래 없음'(F08 ~ F14)에서
    둘씩 뽑는다.
    v0.3(dev 24, 시험 56): G와 J는 넷씩 뽑는다. H는 정답 규칙의 상황 여덟(①부터 ⑧까지 차례로 틀 셋씩)마다 하나를
    뽑는다. I는 법정동 여럿을 가리키는 동 이름(I01 ~ I03)에서 하나, 나머지에서 셋을 뽑는다. K는 돌려 말한 범위 밖
    질문(K01 ~ K06)에서 둘, 사실과 판단이 섞인 질문(K07 ~ K09)에서 하나, 거절할 것처럼 보이지만 답할 수 있는 질문
    (K10 ~ K14)에서 하나를 뽑는다.
    """
    ids = list(templates_of(version))

    def between(first: str, last: str) -> list[str]:
        return [i for i in ids if first <= i <= last]

    if version == "v0.2":
        groups = {letter: (between(f"{letter}01", f"{letter}14"), 4) for letter in "ABCDE"}
        groups["F-범위 밖"] = (between("F01", "F07"), 2)
        groups["F-거래 없음"] = (between("F08", "F14"), 2)
        return groups
    groups = {"G": (between("G01", "G14"), 4)}
    for situation in range(1, 9):
        groups[f"H-{situation}"] = (between(f"H{3 * situation - 2:02d}", f"H{3 * situation:02d}"), 1)
    groups["I-동 이름"] = (between("I01", "I03"), 1)
    groups["I"] = (between("I04", "I14"), 3)
    groups["J"] = (between("J01", "J14"), 4)
    groups["K-범위 밖"] = (between("K01", "K06"), 2)
    groups["K-섞인 질문"] = (between("K07", "K09"), 1)
    groups["K-답할 수 있음"] = (between("K10", "K14"), 1)
    return groups


# 세트마다 묶음에 있어야 하는 틀의 수. 틀이 빠지거나 번호가 묶음 밖에 있으면 문항을 만들지 않는다.
_GROUP_SIZES = {
    "v0.2": {"A": 14, "B": 14, "C": 14, "D": 14, "E": 14, "F-범위 밖": 7, "F-거래 없음": 7},
    "v0.3": {
        "G": 14,
        **{f"H-{situation}": 3 for situation in range(1, 9)},
        "I-동 이름": 3,
        "I": 11,
        "J": 14,
        "K-범위 밖": 6,
        "K-섞인 질문": 3,
        "K-답할 수 있음": 5,
    },
}


def check_templates(version: str) -> None:
    """세트의 틀이 dev_groups의 묶음에 빠짐없이, 정한 수만큼 있는지 본다."""
    groups = dev_groups(version)
    sizes = {name: len(members) for name, (members, _) in groups.items()}
    grouped = {template_id for members, _ in groups.values() for template_id in members}
    stray = sorted(set(templates_of(version)) - grouped)
    if sizes != _GROUP_SIZES[version] or stray:
        raise QuestionSetError(
            f"{version} 세트의 틀이 정한 것과 다릅니다. 묶음마다 있는 수: {sizes}, 있어야 하는 수: "
            f"{_GROUP_SIZES[version]}, 묶음 밖의 번호: {stray}"
        )


def dev_ids(seed: str, version: str = SET_VERSION) -> frozenset[str]:
    """dev에 넣을 틀의 번호. 묶음은 dev_groups에 있다."""
    chosen = set()
    for name, (members, wanted) in dev_groups(version).items():
        left = list(members)
        # draw.py와 같은 까닭으로 random()만 쓴다.
        generator = random.Random(f"{seed}/split/{name}")
        for _ in range(wanted):
            chosen.add(left.pop(int(generator.random() * len(left))))
    return frozenset(chosen)


def build_set(conn: psycopg.Connection, seed: str, version: str = SET_VERSION) -> list[Drawn]:
    """세트의 틀마다 문항을 하나씩 만든다. conn은 읽기 전용 계정의 연결이다."""
    check_templates(version)
    pool, tool = Pool(conn), SqlTool(conn)
    return [draw_question(template, seed, pool, tool) for template in templates_of(version).values()]


def build_records(
    conn: psycopg.Connection, seed: str, drawn: Sequence[Drawn], *, now: datetime, version: str = SET_VERSION
) -> dict[str, dict[str, Any]]:
    """문항을 만든 조건과, 틀마다 버린 횟수와 사유. dev의 기록과 시험의 기록을 따로 낸다.

    버린 사유에는 틀이 어떤 값을 찾는지가 드러난다. 그래서 dev의 기록에는 dev 문항의 것만 적는다. 프롬프트를 고치는
    쪽은 dev의 기록만 본다.
    """
    dev = dev_ids(seed, version)
    pool = Pool(conn)
    conditions = {
        "set": version,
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
    }
    records = {}
    for split in SPLITS:
        mine = [item for item in drawn if (item.question.id in dev) == (split == "dev")]
        records[split] = {
            **conditions,
            "split": split,
            "questions": len(mine),
            "with_sql": sum(item.question.sql is not None for item in mine),
            "traps": sum(len(item.question.traps) for item in mine),
            "rejected": sum(item.rejected.total() for item in mine),
            "draws": {item.question.id: {"rejected": dict(sorted(item.rejected.items()))} for item in mine},
        }
    return records


def refuse_overwrite(folder: Path) -> None:
    """문항 파일이 하나라도 이미 있으면 멈춘다."""
    paths = [path(folder, split) for split in SPLITS for path in (questions_path, record_path)]
    existing = [path.as_posix() for path in paths if path.exists()]
    if existing:
        raise QuestionSetError(
            f"문항 파일이 이미 있습니다: {', '.join(existing)}. 굳힌 문항은 고치지 않습니다. "
            "아직 커밋하지 않은 것을 다시 만들려면 그 파일들을 지우고 다시 돌리세요."
        )


def write_set(folder: Path, drawn: Sequence[Drawn], records: dict[str, dict[str, Any]]) -> None:
    """dev.jsonl과 test.jsonl, 그리고 둘의 만든 기록을 쓴다. 이미 있는 파일은 덮어쓰지 않는다.

    어느 문항이 dev인지는 records에서 읽는다(build_records가 seed로 갈랐다).
    """
    refuse_overwrite(folder)
    folder.mkdir(parents=True, exist_ok=True)
    for split in SPLITS:
        ids = records[split]["draws"]
        dump_questions(questions_path(folder, split), [item.question for item in drawn if item.question.id in ids])
        text = json.dumps(records[split], ensure_ascii=False, indent=2) + "\n"
        record_path(folder, split).write_text(text, encoding="utf-8", newline="\n")
