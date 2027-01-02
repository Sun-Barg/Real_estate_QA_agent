"""검색 시험의 질문 하나와 정답 조문, 질문 파일(JSONL)의 모양.

파일의 한 줄이 질문 하나다.

    {"id": "easylaw-0000", "source": "easylaw", "source_id": "0000", "source_date": "2026-01-01",
     "question": "…", "answers": [{"law_id": "000000", "jo": "000302"}]}

정답은 기관이 그 답에 근거로 적은 조문이고, 여럿이면 모두 정답이다(v0.4 결정 4). 조문은 법제처의 법령ID와 여섯 글자로
가리킨다. 여섯 글자는 조문번호 네 자리와 가지번호 두 자리다. 제3조의2는 000302이고 제16조는 001600이다.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from ..errors import QuestionSetError

# 질문의 출처와 그 이름. 문항 번호의 앞부분으로도 쓴다.
SOURCES = {
    "easylaw": "법제처 생활법령 백문백답",
    "molit": "국토교통부 1차 법령해석",
}

_LAW_ID = re.compile(r"[0-9]+")
_JO = re.compile(r"(?!0000)[0-9]{6}")


@dataclass(frozen=True, order=True)
class ArticleKey:
    """조문 하나의 이름. 법령 안에서의 차례대로 정렬된다."""

    law_id: str  # 법제처의 법령ID. 앞의 0까지 그대로 둔 글자다
    jo: str  # 조문번호 네 자리와 가지번호 두 자리

    def __post_init__(self) -> None:
        if not _LAW_ID.fullmatch(self.law_id):
            raise ValueError(f"법령ID는 숫자로 된 글자여야 합니다: {self.law_id!r}")
        if not _JO.fullmatch(self.jo):
            raise ValueError(f"조문은 숫자 여섯 글자여야 합니다(제3조의2는 000302): {self.jo!r}")

    @classmethod
    def of(cls, law_id: str, number: int, branch: int = 0) -> ArticleKey:
        """조문번호와 가지번호에서 만든다. 제3조의2는 (3, 2)다."""
        return cls(law_id, f"{number:04d}{branch:02d}")

    @property
    def label(self) -> str:
        """사람이 읽는 조문 번호."""
        number, branch = int(self.jo[:4]), int(self.jo[4:])
        return f"제{number}조의{branch}" if branch else f"제{number}조"


@dataclass(frozen=True)
class SearchQuestion:
    id: str  # 출처와 출처의 번호를 이은 것
    source: str
    source_id: str
    source_date: str | None  # 기관의 답이 기준으로 삼은 날(YYYY-MM-DD). 출처에 없으면 None
    question: str
    answers: tuple[ArticleKey, ...]  # 정답 조문. 하나 이상이고 순서에 뜻이 없다

    def __post_init__(self) -> None:
        if not all(isinstance(value, str) for value in (self.source_id, self.question)):
            raise TypeError(f"출처의 번호와 질문은 글자여야 합니다: {self.id!r}")
        if self.source not in SOURCES:
            raise ValueError(f"모르는 출처입니다: {self.source!r}")
        if self.id != f"{self.source}-{self.source_id}":
            raise ValueError(f"문항 번호가 출처의 번호와 다릅니다: {self.id!r}")
        # fromisoformat은 20260101 같은 모양도 받는다. 파일에는 한 모양만 둔다.
        if self.source_date is not None and date.fromisoformat(self.source_date).isoformat() != self.source_date:
            raise ValueError(f"날짜는 YYYY-MM-DD로 적습니다: {self.source_date!r}")
        if not self.question.strip():
            raise ValueError(f"질문의 글이 비었습니다: {self.id}")
        if not self.answers:
            raise ValueError(f"정답 조문이 없습니다: {self.id}")
        if len(set(self.answers)) != len(self.answers):
            raise ValueError(f"정답 조문이 겹칩니다: {self.id}")

    def to_json(self) -> str:
        record = {
            "id": self.id,
            "source": self.source,
            "source_id": self.source_id,
            "source_date": self.source_date,
            "question": self.question,
            "answers": [{"law_id": answer.law_id, "jo": answer.jo} for answer in self.answers],
        }
        return json.dumps(record, ensure_ascii=False)

    @classmethod
    def from_json(cls, line: str) -> SearchQuestion:
        raw = json.loads(line)
        return cls(
            id=raw["id"],
            source=raw["source"],
            source_id=raw["source_id"],
            source_date=raw["source_date"],
            question=raw["question"],
            answers=tuple(ArticleKey(answer["law_id"], answer["jo"]) for answer in raw["answers"]),
        )


def dump_questions(path: Path, questions: Sequence[SearchQuestion]) -> None:
    text = "".join(question.to_json() + "\n" for question in questions)
    path.write_text(text, encoding="utf-8", newline="\n")


def load_questions(path: Path) -> list[SearchQuestion]:
    if not path.is_file():
        raise QuestionSetError(f"질문 파일이 없습니다: {path.as_posix()}")
    questions: list[SearchQuestion] = []
    seen: set[str] = set()
    # splitlines()는 U+2028 같은 글자에서도 나눈다. JSON은 그런 글자를 그대로 적으므로 줄바꿈으로만 나눈다.
    lines = path.read_text(encoding="utf-8").removesuffix("\n").split("\n")
    for number, line in enumerate(lines, start=1):
        try:
            question = SearchQuestion.from_json(line)
        except (ValueError, KeyError, TypeError) as exc:
            # 오류의 글에 시험 질문이 섞이지 않게 줄의 번호와 오류의 종류만 적는다.
            raise QuestionSetError(
                f"{path.as_posix()}의 {number}번째 줄을 읽지 못했습니다({type(exc).__name__})"
            ) from None
        if question.id in seen:
            raise QuestionSetError(f"{path.as_posix()}의 {number}번째 줄: 문항 번호가 겹칩니다: {question.id}")
        seen.add(question.id)
        questions.append(question)
    return questions
