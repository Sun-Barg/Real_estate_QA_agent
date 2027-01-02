"""법령 검색의 채점을 시험하는 가짜 질문, 법령, 순위. 질문의 글과 법령ID는 모두 지어낸 것이다."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from real_estate_qa_agent import paths
from real_estate_qa_agent.report import KST
from real_estate_qa_agent.search_eval import EMBEDDING, HYBRID, KEYWORD, RRF, compare, runs
from real_estate_qa_agent.search_eval.rankings import TOP, Ranking
from real_estate_qa_agent.search_eval.runs import Law, Overlap
from real_estate_qa_agent.search_questions import questions_path
from real_estate_qa_agent.search_questions.spec import ArticleKey, SearchQuestion, dump_questions

NOW = datetime(2027, 1, 14, 21, 3, tzinfo=KST)
COMMIT = "a" * 40
LAWS = (
    Law("000001", "가상주택법", "2026-01-02", 60),
    Law("000002", "가상임대차법", "2026-07-01", 42),
    Law("000003", "가상등기법", "2025-12-31", 30),
)
# 어느 질문의 정답도 아닌 조문. 순위의 빈자리를 채운다
OTHERS = tuple(ArticleKey.of("000003", number) for number in range(1, TOP + 6))


def article(text: str) -> ArticleKey:
    """'2:3-2'는 둘째 법령의 제3조의2, '1:7'은 첫째 법령의 제7조다."""
    law, _, rest = text.partition(":")
    number, _, branch = rest.partition("-")
    return ArticleKey.of(f"{int(law):06d}", int(number), int(branch or 0))


def question(number: int, *answers: str, source: str = "easylaw") -> SearchQuestion:
    return SearchQuestion(
        id=f"{source}-{number}",
        source=source,
        source_id=str(number),
        source_date="2026-01-01",
        question=f"가상의 질문 {number}입니까?",
        answers=tuple(article(text) for text in answers),
    )


def ranking(asked: SearchQuestion, method: str, places: Mapping[int, str] | None = None, *, size: int = TOP) -> Ranking:
    """places가 적은 자리({1: '1:7'}이면 첫째 자리에 제7조)에 그 조문을, 나머지 자리에 정답이 아닌 조문을 놓은 순위."""
    places = places or {}
    others = iter(OTHERS)
    articles = [article(places[place]) if place in places else next(others) for place in range(1, size + 1)]
    return Ranking.of(asked.id, method, [(found, float(size - at)) for at, found in enumerate(articles)])


def overlaps_of(questions: Iterable[SearchQuestion], words: int = 4, shared: int = 1) -> list[Overlap]:
    return [Overlap(asked.id, answer, words, shared) for asked in questions for answer in asked.answers]


def settings(*methods: str) -> dict[str, dict[str, Any]]:
    """방법마다의 설정. 이름이 정해진 넷의 값은 지어낸 것이다."""
    known = {
        KEYWORD: {"k1": 1.5, "b": 0.75},
        EMBEDDING: {"model": "가짜 모델", "revision": "0" * 12},
        HYBRID: {"weight": 0.4},
        RRF: {"k": 60},
    }
    return {method: known.get(method, {"note": method}) for method in methods}


def save_questions(root: Path, split: str, questions: Sequence[SearchQuestion]) -> None:
    """저장소로 삼은 임시 폴더에 질문 파일을 쓴다."""
    path = questions_path(split)
    assert path.is_relative_to(root)  # 진짜 질문 파일을 덮어쓰지 않는다
    path.parent.mkdir(parents=True, exist_ok=True)
    dump_questions(path, questions)


def save_run(name: str, rankings: Sequence[Ranking], questions: Sequence[SearchQuestion], **changes: Any) -> None:
    """검색하는 쪽이 하는 일을 흉내 내어 실행 하나를 쓴다."""
    methods = dict.fromkeys(item.method for item in rankings)
    given: dict[str, Any] = {
        "methods": settings(*methods),
        "laws": LAWS,
        "packages": {"python": "3.13.0"},
        "rankings": rankings,
        "overlaps": overlaps_of(questions),
    }
    runs.write_run(name, runs.start_run(name, now=NOW), **{**given, **changes})


def use_folder_as_repository(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """임시 폴더를 저장소로 삼는다. 커밋하지 않은 변경이 없고, 평가 계획이 굳어 하이브리드와 견줄 쪽이 정해진 저장소다."""
    folder = tmp_path / "repository"
    folder.mkdir()
    monkeypatch.setattr(paths, "repo_root", lambda: folder)
    monkeypatch.setattr(paths, "results_dir", lambda: folder / "results" / "v0.4")
    monkeypatch.setattr(runs, "git_state", lambda: (COMMIT, False))
    monkeypatch.setattr(compare, "HYBRID_BASELINE", EMBEDDING)
    return folder
