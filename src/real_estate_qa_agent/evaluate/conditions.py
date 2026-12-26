"""실행의 조건 파일(conditions.json)과 이어 하기 전의 대조(2026-12-22에 정한 것 4).

조건이 다른 기록이 한 폴더에 섞이면 그 정답률이 어느 조건의 것인지 말할 수 없다. 그래서 시작할 때 조건을 쓰고, 이어
할 때 다시 구한 조건과 하나라도 다르면 시작하지 않는다.

- same: 이어 할 때 견주는 것. 시험 세트는 여기에 커밋도 들어가고, 커밋하지 않은 변경이 있으면 시작하지 않는다.
- noted: 적어만 두는 것. dev는 커밋하지 않은 채로도 돌리므로 커밋을 견주지 않는다.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import asdict
from datetime import datetime
from importlib.metadata import version
from pathlib import Path
from typing import Any

from .. import model as model_settings
from .. import paths
from ..answer import ANSWER_SCHEMA
from ..errors import EvaluateError
from ..prompt import SystemPrompt
from ..questions.spec import Question
from ..records import RECORDS_FILE
from ..sqltool import SqlLimits, tool_spec
from . import asks_test_questions

CONDITIONS_FILE = "conditions.json"
_PACKAGES = ("langgraph", "langchain-core", "langchain-anthropic", "anthropic", "psycopg")


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _json_sha256(value: object) -> str:
    return _sha256(json.dumps(value, ensure_ascii=False, sort_keys=True))


def questions_sha256(path: Path) -> str:
    """문항 파일의 해시. read_text가 줄 끝을 \\n으로 맞춰 읽으므로 Windows에서 받은 파일도 같은 해시가 나온다."""
    return _sha256(path.read_text(encoding="utf-8"))


def _same_folder(first: str, second: Path) -> bool:
    try:
        return os.path.samefile(first, second)
    except OSError:
        return False


def git_state(*, outside: str | None = None) -> tuple[str | None, bool]:
    """(커밋, 커밋하지 않은 변경이 있는지). git이 없거나 이 과제의 저장소가 아니면 (None, True).

    git은 저장소 맨 위(paths.repo_root)에서 돌린다. 명령을 돌린 폴더에서 돌리면, 그 폴더가 다른 저장소일 때 그 저장소의
    커밋이 이 실행의 조건으로 적힌다. 맨 위 폴더가 저장소가 아니고 다른 저장소의 아래에 놓인 것일 때도 그 저장소의
    커밋을 적지 않는다(git이 알려 주는 맨 위가 이 폴더와 같은지 본다).
    outside를 주면 저장소 맨 위의 그 폴더에서 달라진 것은 변경으로 세지 않는다.
    """
    root = paths.repo_root()
    status = ["status", "--porcelain"]
    if outside is not None:
        status += ["--", ":(top)", f":(top,exclude){outside}"]
    outputs = []
    for command in (["rev-parse", "--show-toplevel"], ["rev-parse", "HEAD"], status):
        try:
            done = subprocess.run(
                ["git", *command], cwd=root, capture_output=True, text=True, encoding="utf-8", check=False
            )
        except OSError:
            return None, True
        if done.returncode != 0:
            return None, True
        outputs.append(done.stdout.strip())
    top, commit, changes = outputs
    if not _same_folder(top, root):
        return None, True
    return commit, bool(changes)


def build_conditions(
    *,
    set_name: str,
    questions_file: Path,
    questions: Sequence[Question],
    repeats: int,
    model: str,
    limits: SqlLimits,
    prompt: SystemPrompt,
    server: str,
    now: datetime,
) -> dict[str, Any]:
    commit, uncommitted = git_state()
    same: dict[str, Any] = {
        "set": set_name,
        "question_ids": [question.id for question in questions],
        "repeats": repeats,
        "questions_sha256": questions_sha256(questions_file),
        "prompt_version": prompt.version,
        "prompt_sha256": prompt.sha256,
        "tool_sha256": _json_sha256(tool_spec(limits)),
        "schema_sha256": _json_sha256(ANSWER_SCHEMA),
        "model": model,
        "effort": model_settings.EFFORT,
        "max_tokens": model_settings.MAX_TOKENS,
        "max_retries": model_settings.MAX_RETRIES,
        "timeout_s": model_settings.TIMEOUT_S,
        "sql_limits": asdict(limits),
        "packages": {"python": platform.python_version(), **{name: version(name) for name in _PACKAGES}},
        "postgresql": server,
    }
    noted: dict[str, Any] = {
        "made_at": now.isoformat(timespec="seconds"),
        "platform": platform.system(),
        "commit": commit,
        "uncommitted": uncommitted,
    }
    if asks_test_questions(set_name):
        if commit is None or uncommitted:
            raise EvaluateError(
                "시험 세트는 커밋하지 않은 변경이 없는 저장소에서만 시작합니다. "
                "어느 코드와 프롬프트로 낸 숫자인지 커밋 하나로 말할 수 있어야 합니다. git status를 보세요."
            )
        same["commit"] = commit
    return {"same": same, "noted": noted}


def differences(saved: Mapping[str, Any], now: Mapping[str, Any]) -> list[str]:
    """이어 하면 안 되는 까닭: 처음의 조건과 지금의 조건에서 다른 것의 이름과 값."""
    return [
        f"{name}: 처음 {saved.get(name)!r}, 지금 {now.get(name)!r}"
        for name in {**saved, **now}
        if saved.get(name) != now.get(name)
    ]


def read_conditions(folder: Path) -> dict[str, Any]:
    path = folder / CONDITIONS_FILE
    if not path.is_file():
        raise EvaluateError(f"조건 파일이 없습니다: {path.as_posix()}. 실행 이름을 확인하세요.")
    return json.loads(path.read_text(encoding="utf-8"))


def open_run(folder: Path, conditions: Mapping[str, Any]) -> None:
    """실행 폴더를 만들고 조건을 쓴다. 기록이 있는 실행이면 고쳐 쓰지 않고 처음의 조건과 같은지 견준다."""
    if (folder / RECORDS_FILE).exists():
        found = differences(read_conditions(folder)["same"], conditions["same"])
        if found:
            raise EvaluateError(
                f"{folder.name}은(는) 이미 있는 실행이고 조건이 처음과 다릅니다. 섞이지 않게 다른 이름으로 시작하세요. "
                + " / ".join(found)
            )
        return
    folder.mkdir(parents=True, exist_ok=True)
    text = json.dumps(conditions, ensure_ascii=False, indent=2) + "\n"
    (folder / CONDITIONS_FILE).write_text(text, encoding="utf-8", newline="\n")
