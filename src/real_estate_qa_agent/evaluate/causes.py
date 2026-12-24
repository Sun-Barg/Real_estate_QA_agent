"""'SQL 결과 틀림'의 세부 원인: 손으로 붙여 적어 둔 파일을 읽고 확인한다(결정 9와 2026-12-24에 정한 것 5).

채점기는 답의 표가 정답과 다르다는 것까지만 안다. SQL의 어디가 달랐는지는 SQL을 읽고 붙인다(Claude가 먼저 붙이고
작성자가 모두 확인한다). 붙인 원인은 요약에 합치기만 하고 맞고 틀림을 바꾸지 않는다.

    results/v0.2/<실행 이름>_causes.jsonl    틀린 실행 하나가 한 줄이다
    {"question_id": "C08", "repeat": 1, "cause": "묻지 않은 행을 함께 적음", "why": "25개 구를 모두 적었다"}

원인마다의 뜻과 하나를 고르는 규칙은 docs/evaluation_v0.2.md에 있다. results/ 아래에서 손으로 쓰는 파일은 이것뿐이다.
"""

from __future__ import annotations

import json
from collections.abc import Collection
from pathlib import Path

from ..errors import EvaluateError
from .runner import Key

# 실행 기록과 달리 저장소에 올리는 파일이다. 결과를 어디에 쓰든(--out) 읽는 곳은 하나로 둔다.
CAUSES_DIR = Path(__file__).resolve().parents[3] / "results/v0.2"

# 순서에 뜻이 있다. 둘 이상을 고쳐야 정답과 같아지는 답에는 앞선 것을 붙인다.
CAUSES = (
    "지역·기간·면적 조건",
    "해제 건 처리",
    "집계와 단위",
    "정렬과 상위 N",
    "날짜 기준",
    "묻지 않은 행을 함께 적음",
    "질문 해석",
    "기타",
)


def causes_path(name: str) -> Path:
    return CAUSES_DIR / f"{name}_causes.jsonl"


def _read_line(line: str, wrong: Collection[Key]) -> tuple[Key, str]:
    """한 줄의 ((문항 번호, 회차), 원인). 맞지 않으면 까닭을 적은 ValueError를 낸다."""
    try:
        entry = json.loads(line)
        key = (entry["question_id"], entry["repeat"])
        expected, cause, why = key in wrong, entry["cause"], entry["why"].strip()
    except (ValueError, KeyError, TypeError, AttributeError):
        raise ValueError("question_id, repeat, cause, why를 담은 JSON 한 줄이어야 합니다") from None
    if not expected:
        raise ValueError(f"{key[0]} {key[1]}회차는 이번 채점에서 'SQL 결과 틀림'이 아닙니다")
    if cause not in CAUSES:
        raise ValueError(f"cause는 이 가운데 하나여야 합니다: {', '.join(CAUSES)}")
    if not why:
        raise ValueError("why가 비어 있습니다")
    return key, cause


def read_causes(path: Path, wrong: Collection[Key]) -> dict[Key, str]:
    """실행마다 붙인 원인. wrong은 이번 채점에서 'SQL 결과 틀림'인 실행들이다. 파일이 없으면 비어 있다.

    맞지 않는 줄이 있으면 건너뛰지 않고 멈춘다. 다시 채점해 갈래가 달라진 실행이면 적어 둔 원인도 다시 봐야 한다.
    """
    if not path.is_file():
        return {}
    causes: dict[Key, str] = {}
    # 손으로 쓰는 파일이라 편집기가 맨 앞에 BOM을 붙였어도 읽는다.
    for number, line in enumerate(path.read_text(encoding="utf-8-sig").split("\n"), start=1):
        if not line.strip():
            continue
        try:
            key, cause = _read_line(line, wrong)
            if key in causes:
                raise ValueError(f"{key[0]} {key[1]}회차를 두 번 적었습니다")
        except ValueError as exc:
            raise EvaluateError(f"{path.as_posix()}의 {number}번째 줄이 맞지 않습니다. {exc}.") from None
        causes[key] = cause
    return causes
