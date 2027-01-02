"""실행 기록: 한 줄이 질문 하나의 실행 하나인 JSONL(v0.2 결정 10, 11).

    data/runs/v0.4/<실행 이름>/records.jsonl    평가 실행(evaluate run)이 쓴다
    data/runs/v0.4/ask/records.jsonl            ask가 쓴다
    data/runs/v0.4/lost/records.jsonl           깨져서 뺀 줄에 쓴 돈을 손으로 적는다(CLAUDE.md)

- 폴더는 저장소 맨 위에서 구한다(paths.runs_dir). 판마다 폴더가 따로이고 쓴 돈도 따로 센다. 지난 판의 기록은
  data/runs/v0.2/와 data/runs/v0.3/에 그대로 있고 이 코드는 그것을 읽지도 고치지도 않는다.
- 질문이 끝날 때마다 한 줄을 덧붙이고 바로 디스크에 내린다. 이미 쓴 줄은 고치지 않는다. 채점 결과도 여기에 되쓰지
  않고 따로 둔다(evaluate grade). 기록은 돈을 내고 얻은 것이고 채점은 언제든 다시 할 수 있다.
- 이 판에 쓴 돈은 이 폴더 아래 모든 기록의 cost_usd를 더한 것이다. 장부를 따로 두면 둘이 어긋날 수 있다. 저장소를
  다른 폴더에 한 벌 더 받아 돌리면 그쪽의 기록은 여기서 보이지 않아 합에서 빠진다.
- 도구가 돌려준 거래 행이 들어 있어 저장소에 올리지 않는다(data/는 .gitignore에 있다).
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, ToolMessage

from .errors import EvaluateError
from .graph import AgentRun
from .logs import redact
from .meter import ModelCall
from .paths import RUN_VERSION

RECORDS_FILE = "records.jsonl"
ASK_RUN = "ask"  # ask의 기록이 들어가는 폴더 이름. 평가 실행은 이 이름을 쓸 수 없다
LOST_RUN = "lost"  # 깨져서 뺀 줄에 쓴 돈을 적어 두는 폴더 이름. 평가 실행은 이 이름도 쓸 수 없다

# 이 판 전체에 쓰기로 한 돈(v0.4 결정 9. v0.2의 30달러, v0.3의 80달러와 따로 센다). 평가 실행과 ask를 모두 더해 견준다.
# v0.4는 에이전트를 재지 않아 유료 실행의 계획이 없다. 생기면 돌리기 전에 작성자에게 묻는다.
TOTAL_LIMIT_USD = Decimal(20)
TOTAL_NAME = f"{RUN_VERSION} 전체"  # 상한에 닿았을 때와 쓴 돈을 알릴 때 이 판의 합을 부르는 이름
# 상한까지 이만큼 남지 않았으면 질문을 새로 시작하지 않는다. 시작한 질문은 끝까지 돌리므로 질문 하나가 이보다 비싸면
# 상한을 조금 넘을 수 있다. 그때는 Console의 월 한도가 막는다.
RESERVE_USD = Decimal(1)


def _plain(message: AnyMessage) -> dict[str, Any]:
    """메시지를 JSON으로 옮긴다. 내용은 받은 그대로이고, 도구가 돌려준 표는 record의 sql에 따로 있다."""
    if isinstance(message, HumanMessage):
        return {"role": "user", "content": message.content}
    if isinstance(message, AIMessage):
        return {"role": "assistant", "content": message.content}
    if isinstance(message, ToolMessage):
        return {
            "role": "tool",
            "tool_call_id": message.tool_call_id,
            "status": message.status,
            "content": message.content,
        }
    raise TypeError(f"기록할 줄 모르는 메시지입니다: {type(message).__name__}")


def make_record(
    question: str,
    run: AgentRun | None,
    calls: Sequence[ModelCall],
    *,
    started_at: datetime,
    elapsed_s: float,
    prompt_version: int,
    prompt_sha256: str,
) -> dict[str, Any]:
    """질문 하나의 기록. run이 None이면 도중에 끊긴 실행이고, 그때까지의 모델 요청(calls)만 남는다."""
    return {
        "started_at": started_at.isoformat(timespec="seconds"),
        "elapsed_s": round(elapsed_s, 3),
        "question": question,
        "prompt_version": prompt_version,
        "prompt_sha256": prompt_sha256,
        "outcome": run.outcome.value if run else None,
        "detail": run.detail if run else "",
        "answer": asdict(run.answer) if run and run.answer else None,
        "cost_usd": float(sum((call.cost_usd for call in calls), Decimal(0))),
        "calls": [
            {**asdict(call), "elapsed_s": round(call.elapsed_s, 3), "cost_usd": float(call.cost_usd)} for call in calls
        ],
        "sql": [{**asdict(result), "elapsed_s": round(result.elapsed_s, 3)} for result in run.sql_results]
        if run
        else [],
        "messages": [_plain(message) for message in run.messages] if run else [],
    }


def _masked(value: Any, secrets: Sequence[str | None]) -> Any:
    """기록에 든 글자 값을 모두 가린 사본. 모양이 틀린 도구 호출에서는 모델이 키의 이름도 정하므로 키도 가린다."""
    if isinstance(value, str):
        return redact(value, secrets)
    if isinstance(value, Mapping):
        return {_masked(key, secrets): _masked(item, secrets) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_masked(item, secrets) for item in value]
    return value


def _ends_mid_line(path: Path) -> bool:
    """파일이 줄바꿈 없이 끝나는지. 손으로 줄을 빼고 저장하면 그럴 수 있다(CLAUDE.md의 깨진 줄을 빼는 절차)."""
    if not path.is_file() or path.stat().st_size == 0:
        return False
    with path.open("rb") as file:
        file.seek(-1, os.SEEK_END)
        return file.read(1) != b"\n"


def append_record(path: Path, record: Mapping[str, Any], *, secrets: Iterable[str | None] = ()) -> None:
    """기록 한 줄을 덧붙이고 디스크에 내린다. secrets의 값이 섞여 들어갔으면 가린다."""
    # 가린 뒤에 JSON으로 바꾼다. JSON으로 바꾼 줄을 가리면 이스케이프까지 지워져 읽지 못하는 줄이 될 수 있다.
    line = json.dumps(_masked(record, tuple(secrets)), ensure_ascii=False, allow_nan=False)
    path.parent.mkdir(parents=True, exist_ok=True)
    start = "\n" if _ends_mid_line(path) else ""  # 그대로 이어 쓰면 앞 줄에 붙어 두 줄을 모두 읽지 못한다
    # 모델이 짝이 없는 서로게이트(\ud83d 같은 것)를 내면 UTF-8로 쓸 수 없다. backslashreplace가 바꿔 쓰는 모양이
    # JSON의 이스케이프와 같아서 다시 읽으면 원래 글자가 된다.
    with path.open("a", encoding="utf-8", errors="backslashreplace", newline="\n") as file:
        file.write(start + line + "\n")
        file.flush()
        os.fsync(file.fileno())


def read_records(path: Path) -> list[dict[str, Any]]:
    """기록 파일을 읽는다. 파일이 없으면 빈 목록이다. 읽지 못하는 줄이 있으면 건너뛰지 않고 멈춘다."""
    if not path.is_file():
        return []
    text = path.read_text(encoding="utf-8")
    records = []
    # JSON은 U+2028 같은 글자를 그대로 적으므로 splitlines()로 나누지 않는다.
    for number, line in enumerate(text.removesuffix("\n").split("\n") if text else [], start=1):
        try:
            records.append(json.loads(line))
        except ValueError:
            raise EvaluateError(
                f"{path.as_posix()}의 {number}번째 줄을 읽지 못했습니다. 쓰는 도중에 끊긴 줄일 수 있습니다. "
                "그 줄에 쓴 돈을 셀 수 없어 멈춥니다. 이 줄을 어떻게 다룰지는 CLAUDE.md에 있습니다."
            ) from None
    return records


def spent_in(path: Path) -> Decimal:
    """기록 파일 하나에 적힌 비용의 합(달러)."""
    return sum((Decimal(str(record["cost_usd"])) for record in read_records(path)), Decimal(0))


def spent_usd(root: Path) -> Decimal:
    """root 아래 모든 실행의 비용의 합(달러)."""
    return sum((spent_in(path) for path in sorted(root.glob(f"*/{RECORDS_FILE}"))), Decimal(0))


def budget_refusal(name: str, spent: Decimal, limit: Decimal) -> str | None:
    """쓴 돈이 상한에 가까워 질문을 새로 시작하면 안 되면 그 까닭. 시작해도 되면 None."""
    if limit - spent >= RESERVE_USD:
        return None
    return f"{name}의 상한 {limit}달러까지 {RESERVE_USD}달러가 남지 않았습니다(쓴 돈 {spent:.2f}달러)"
