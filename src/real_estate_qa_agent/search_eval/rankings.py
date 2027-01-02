"""순위 파일(JSONL)의 모양과 줄을 세우는 규칙.

한 줄이 질문 하나를 방법 하나로 찾은 결과다. 위에서부터 20개까지 적는다.

    {"question_id": "easylaw-0000", "method": "keyword", "ranked": [{"law_id": "000000", "jo": "000302", "score": 7.25}]}

규칙은 하나다. 점수가 높은 것이 위이고, 점수가 같으면 조문의 차례(법령ID, 조문 번호)를 따른다. 같은 점수의 차례를 정해
두지 않으면 DB가 돌려주는 차례에 따라 위 10개가 달라져, 같은 것을 다시 재도 숫자가 같지 않을 수 있다. 검색하는 쪽은
Ranking.of()로 만든다. 읽는 쪽은 규칙과 다른 줄을 고쳐 읽지 않고 멈춘다. 점수를 반올림해 적으려면 줄을 세우기 전에 한다.
세운 뒤에 반올림하면 달랐던 점수가 같아져 규칙과 어긋날 수 있다.

찾은 것이 없는 문항은 ranked를 빈 목록으로 적는다. 줄 자체가 없는 문항은 찾지 못한 것인지 돌다가 빠진 것인지 알 수
없다. 0으로 세면 점수가 낮아지고 빼고 세면 높아지므로, 어느 쪽으로도 세지 않고 멈춘다(arrange).
"""

from __future__ import annotations

import heapq
import json
import math
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path

from ..errors import EvaluateError
from ..search_questions.spec import ArticleKey, SearchQuestion

TOP = 20  # 문항마다 적는 조문의 수. 가장 깊이 보는 지표가 recall@20이다
_METHOD = re.compile(r"[a-z0-9][a-z0-9._-]*")


@dataclass(frozen=True)
class Found:
    """찾은 조문 하나와 그 점수."""

    article: ArticleKey
    score: float

    def __post_init__(self) -> None:
        # True와 False도 int라서 따로 막는다. NaN은 크고 작음이 없어 줄을 세울 수 없다.
        if isinstance(self.score, bool) or not isinstance(self.score, int | float) or not math.isfinite(self.score):
            raise ValueError(f"점수는 유한한 수여야 합니다: {self.score!r}")

    @property
    def place(self) -> tuple[float, ArticleKey]:
        """줄을 세우는 값. 작은 것이 위다."""
        return -self.score, self.article


@dataclass(frozen=True)
class Ranking:
    """질문 하나를 방법 하나로 찾은 결과. ranked는 위에서부터다."""

    question_id: str
    method: str
    ranked: tuple[Found, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.question_id, str) or not self.question_id:
            raise ValueError(f"문항 번호가 없습니다: {self.question_id!r}")
        if not _METHOD.fullmatch(self.method):
            raise ValueError(f"방법의 이름은 소문자, 숫자, 점, 밑줄, 붙임표로 적습니다: {self.method!r}")
        if len(self.ranked) > TOP:
            raise ValueError(f"조문을 {TOP}개까지만 적습니다: {len(self.ranked)}개")
        if len({found.article for found in self.ranked}) != len(self.ranked):
            raise ValueError("같은 조문이 두 번 있습니다")
        for above, below in pairwise(self.ranked):
            if above.place > below.place:
                raise ValueError(
                    "차례가 규칙(점수가 높은 것부터, 같으면 법령ID와 조문 번호의 차례)과 다릅니다: "
                    f"{above.article.law_id} {above.article.label} 다음에 {below.article.law_id} {below.article.label}"
                )

    @classmethod
    def of(cls, question_id: str, method: str, scored: Iterable[tuple[ArticleKey, float]]) -> Ranking:
        """점수를 매긴 조문들에서 위 20개를 골라 규칙대로 줄을 세운다. 찾지 못한 조문은 넣지 않고 준다."""
        found = (Found(article, score) for article, score in scored)
        return cls(question_id, method, tuple(heapq.nsmallest(TOP, found, key=lambda item: item.place)))

    def tied_after(self, cutoff: int) -> bool:
        """cutoff번째와 그다음의 점수가 같은지. 같으면 위 cutoff개에 무엇이 드는지를 조문의 차례가 정한 것이다."""
        return len(self.ranked) > cutoff and self.ranked[cutoff - 1].score == self.ranked[cutoff].score

    def to_json(self) -> str:
        record = {
            "question_id": self.question_id,
            "method": self.method,
            "ranked": [
                {"law_id": found.article.law_id, "jo": found.article.jo, "score": found.score} for found in self.ranked
            ],
        }
        return json.dumps(record, ensure_ascii=False)

    @classmethod
    def from_json(cls, line: str) -> Ranking:
        raw = json.loads(line)
        ranked = tuple(Found(ArticleKey(item["law_id"], item["jo"]), item["score"]) for item in raw["ranked"])
        return cls(raw["question_id"], raw["method"], ranked)


def dump_rankings(path: Path, rankings: Iterable[Ranking]) -> None:
    path.write_text("".join(ranking.to_json() + "\n" for ranking in rankings), encoding="utf-8", newline="\n")


def load_rankings(path: Path) -> list[Ranking]:
    if not path.is_file():
        raise EvaluateError(f"순위 파일이 없습니다: {path.as_posix()}")
    rankings = []
    for number, line in enumerate(path.read_text(encoding="utf-8").removesuffix("\n").split("\n"), start=1):
        try:
            rankings.append(Ranking.from_json(line))
        except (ValueError, KeyError, TypeError) as exc:
            raise EvaluateError(
                f"{path.as_posix()}의 {number}번째 줄을 읽지 못했습니다({type(exc).__name__}: {exc})"
            ) from None
    return rankings


def _some(ids: Sequence[str]) -> str:
    return ", ".join(ids[:5]) + (f" 밖에 {len(ids) - 5}개" if len(ids) > 5 else "")


def arrange(rankings: Iterable[Ranking], questions: Sequence[SearchQuestion]) -> dict[str, list[Ranking]]:
    """방법마다, 질문 파일의 차례로 놓은 순위. 방법의 차례는 파일에 처음 나온 차례다.

    모든 방법에 모든 문항이 한 번씩 있어야 한다. 빠지거나 겹치거나 모르는 문항이 있으면 멈춘다.
    """
    known = {question.id for question in questions}
    found: dict[str, dict[str, Ranking]] = {}
    for ranking in rankings:
        ours = found.setdefault(ranking.method, {})
        if ranking.question_id not in known:
            raise EvaluateError(f"{ranking.method}의 순위에 질문 파일에 없는 문항이 있습니다: {ranking.question_id}")
        if ranking.question_id in ours:
            raise EvaluateError(f"{ranking.method}의 순위에 같은 문항이 두 번 있습니다: {ranking.question_id}")
        ours[ranking.question_id] = ranking
    if not found:
        raise EvaluateError("순위가 하나도 없습니다.")
    for method, ours in found.items():
        missing = [question.id for question in questions if question.id not in ours]
        if missing:
            raise EvaluateError(
                f"{method}의 순위에 빠진 문항이 {len(missing)}개 있습니다: {_some(missing)}. "
                "찾은 것이 없는 문항도 빈 목록으로 적어야 합니다. 빠진 문항을 어느 쪽으로도 세지 않고 멈춥니다."
            )
    return {method: [ours[question.id] for question in questions] for method, ours in found.items()}
