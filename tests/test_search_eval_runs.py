"""검색 실행 하나가 남기는 파일: 이름, 쓰고 다시 읽기, 쓰지 않는 경우(시험을 두 번 재기, 커밋하지 않은 변경, 빠진 것)."""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC
from pathlib import Path
from typing import Any

import pytest
from fake_search import (
    COMMIT,
    LAWS,
    NOW,
    article,
    overlaps_of,
    question,
    ranking,
    save_questions,
    save_run,
    settings,
    use_folder_as_repository,
)

from real_estate_qa_agent.errors import EvaluateError, QuestionSetError
from real_estate_qa_agent.evaluate.conditions import questions_sha256
from real_estate_qa_agent.search_eval import TEST_METHODS, compare, runs
from real_estate_qa_agent.search_eval.rankings import Ranking
from real_estate_qa_agent.search_eval.runs import Law, Overlap, read_run, run_file, split_of, start_run, write_run
from real_estate_qa_agent.search_questions import questions_path

QUESTIONS = [question(1, "1:7"), question(2, "1:3-2", "2:10"), question(3, "2:1", source="molit")]


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = use_folder_as_repository(tmp_path, monkeypatch)
    for split in ("dev", "test"):
        save_questions(folder, split, QUESTIONS)
    return folder


def rankings_of(methods: Sequence[str] = TEST_METHODS) -> list[Ranking]:
    return [ranking(asked, method) for method in methods for asked in QUESTIONS]


def saved(repo: Path) -> list[str]:
    folder = repo / "results" / "v0.4"
    return sorted(path.name for path in folder.iterdir()) if folder.is_dir() else []


# ---- 이름


@pytest.mark.parametrize(
    ("name", "split"), [("dev", "dev"), ("dev-arctic-2", "dev"), ("test", "test"), ("test-2", "test")]
)
def test_name_tells_which_questions_were_asked(name: str, split: str) -> None:
    """시험의 결과는 언제나 test로 시작하는 파일이다. 그래서 열지 않을 파일을 이름으로 안다."""
    assert split_of(name) == split


@pytest.mark.parametrize(
    "name", ["", "final", "tests", "dev_test", "dev-", "Dev", "dev/../test", "pretest", "dev-한글"]
)
def test_other_names_are_refused(name: str) -> None:
    for use in (split_of, read_run, lambda name: start_run(name, now=NOW)):
        with pytest.raises(EvaluateError, match="dev나 test로 시작하고"):
            use(name)


# ---- 쓰고 다시 읽기


def test_run_is_written_and_read_back(repo: Path) -> None:
    overlaps = [
        Overlap("easylaw-2", article("2:10"), 5, 0),
        Overlap("easylaw-1", article("1:7"), 3, 3),
        Overlap("molit-3", article("2:1"), 0, 0),
        Overlap("easylaw-2", article("1:3-2"), 5, 2),
    ]
    save_run("test", rankings_of(), QUESTIONS, overlaps=overlaps, packages={"python": "3.13.0", "가짜": "1.2"})
    assert saved(repo) == ["test_conditions.json", "test_overlaps.jsonl", "test_rankings.jsonl"]
    assert not any(b"\r" in path.read_bytes() for path in (repo / "results" / "v0.4").iterdir())

    run = read_run("test")
    assert (run.name, run.split, run.questions) == ("test", "test", QUESTIONS)
    assert run.conditions == {
        "split": "test",
        "questions_sha256": questions_sha256(questions_path("test")),
        "started_at": "2027-01-14T21:03:00+09:00",
        "commit": COMMIT,
        "uncommitted": False,
        "methods": settings(*TEST_METHODS),
        "laws": [
            {"law_id": "000001", "name": "가상주택법", "effective": "2026-01-02", "articles": 60},
            {"law_id": "000002", "name": "가상임대차법", "effective": "2026-07-01", "articles": 42},
            {"law_id": "000003", "name": "가상등기법", "effective": "2025-12-31", "articles": 30},
        ],
        "packages": {"python": "3.13.0", "가짜": "1.2"},
    }
    assert run.laws == {law.law_id: law for law in LAWS}
    assert list(run.rankings) == list(TEST_METHODS)
    assert [item for ours in run.rankings.values() for item in ours] == rankings_of()
    assert run.overlaps == {(item.question_id, item.article): item for item in overlaps}


def test_text_of_the_questions_is_not_copied_into_the_run(repo: Path) -> None:
    save_run("dev", rankings_of(), QUESTIONS)
    written = "".join(path.read_text(encoding="utf-8") for path in (repo / "results" / "v0.4").iterdir())
    assert "easylaw-1" in written and "가상의 질문" not in written


# ---- 시작하지 않는 경우


def test_existing_run_is_never_overwritten(repo: Path) -> None:
    started = {name: start_run(name, now=NOW) for name in ("dev", "test")}
    for name in ("dev", "test"):
        save_run(name, rankings_of(), QUESTIONS)
        before = {path.name: path.read_bytes() for path in (repo / "results" / "v0.4").iterdir()}
        with pytest.raises(EvaluateError, match=f"{name}은\\(는\\) 이미 있는 실행입니다"):
            start_run(name, now=NOW)
        with pytest.raises(EvaluateError, match="덮어쓰지 않습니다"):  # 시작할 때 없었어도 쓸 때 다시 본다
            write_run(
                name,
                started[name],
                methods=settings(*TEST_METHODS),
                laws=LAWS,
                packages={},
                rankings=rankings_of(),
                overlaps=overlaps_of(QUESTIONS),
            )
        assert {path.name: path.read_bytes() for path in (repo / "results" / "v0.4").iterdir()} == before


@pytest.mark.parametrize("left", [runs.CONDITIONS, runs.RANKINGS, runs.OVERLAPS])
def test_any_one_of_the_files_means_the_run_exists(repo: Path, left: str) -> None:
    save_run("test", rankings_of(), QUESTIONS)
    for path in (repo / "results" / "v0.4").iterdir():
        if path != run_file("test", left):
            path.unlink()
    with pytest.raises(EvaluateError, match=f"이미 있는 실행입니다\\(test_{left}\\)"):
        start_run("test", now=NOW)
    start_run("dev", now=NOW)  # 다른 실행은 그대로 시작한다


@pytest.mark.parametrize("state", [(COMMIT, True), (None, True), (None, False)])
def test_test_run_needs_everything_committed(
    repo: Path, state: tuple[str | None, bool], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(runs, "git_state", lambda: state)
    with pytest.raises(EvaluateError, match="커밋하지 않은 변경이 없는 저장소에서만"):
        start_run("test", now=NOW)
    started = start_run("dev", now=NOW)  # dev는 적어만 둔다
    assert (started["commit"], started["uncommitted"]) == state


def test_test_run_waits_for_the_plan(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """하이브리드와 견줄 쪽은 평가 계획을 굳힐 때 정한다. 그 전에는 시험을 시작하지 못하고 dev만 돌린다."""
    monkeypatch.setattr(compare, "HYBRID_BASELINE", None)
    with pytest.raises(EvaluateError, match="평가 계획이 아직 굳지 않아"):
        start_run("test", now=NOW)
    start_run("dev", now=NOW)


def test_start_is_written_in_korean_time(repo: Path) -> None:
    assert start_run("dev", now=NOW.astimezone(UTC))["started_at"] == "2027-01-14T21:03:00+09:00"


def test_question_file_is_read_before_searching(repo: Path) -> None:
    questions_path("test").unlink()
    with pytest.raises(QuestionSetError, match="질문 파일이 없습니다"):
        start_run("test", now=NOW)


# ---- 쓰지도 읽지도 않는 실행


@pytest.mark.parametrize(
    ("name", "changes", "message"),
    [
        ("dev", {"rankings": rankings_of()[1:]}, "keyword의 순위에 빠진 문항이 1개 있습니다: easylaw-1"),
        ("dev", {"methods": settings("keyword", "embedding", "hybrid")}, "설정을 적은 방법"),
        ("dev", {"methods": settings(*TEST_METHODS, "other")}, "설정을 적은 방법"),
        ("test", {"rankings": rankings_of(TEST_METHODS[:3]), "methods": settings(*TEST_METHODS[:3])}, "만 잽니다"),
        (
            "test",
            {"rankings": rankings_of((*TEST_METHODS, "other")), "methods": settings(*TEST_METHODS, "other")},
            "만 잽니다",
        ),
        ("dev", {"laws": LAWS[1:]}, "정답 조문의 법령을 검색하지 않았습니다: easylaw-1의 법령ID 000001"),
        ("dev", {"laws": [LAWS[0], LAWS[2]]}, "검색하지 않았습니다: easylaw-2의 법령ID 000002"),  # 둘째 정답의 법령
        ("dev", {"laws": LAWS[:2]}, "검색한 법령이 아닌 것이 있습니다: easylaw-1의 법령ID 000003"),
        ("dev", {"overlaps": overlaps_of(QUESTIONS)[1:]}, "정답 조문과 맞지 않는 문항이 1개 있습니다: easylaw-1"),
        ("dev", {"overlaps": overlaps_of(QUESTIONS) * 2}, "같은 정답 조문에 두 번 있습니다: easylaw-1"),
        (
            "dev",
            {"overlaps": [*overlaps_of(QUESTIONS), Overlap("easylaw-1", article("1:8"), 1, 1)]},
            "정답 조문과 맞지 않는 문항이 1개 있습니다: easylaw-1",
        ),
    ],
)
def test_run_that_cannot_be_graded_leaves_no_file(repo: Path, name: str, changes: dict[str, Any], message: str) -> None:
    given = {"rankings": rankings_of(), **changes}
    with pytest.raises(EvaluateError, match=message):
        save_run(name, given.pop("rankings"), QUESTIONS, **given)
    assert saved(repo) == []


def test_dev_may_try_other_methods(repo: Path) -> None:
    methods = ("keyword", "hybrid-w03", "embedding-arctic")
    save_run("dev", rankings_of(methods), QUESTIONS)
    assert list(read_run("dev").rankings) == list(methods)


def test_questions_changed_after_the_run_are_not_graded(repo: Path) -> None:
    started = start_run("dev", now=NOW)
    save_run("dev", rankings_of(), QUESTIONS)
    changed = [replace(QUESTIONS[0], answers=(article("1:8"),)), *QUESTIONS[1:]]
    save_questions(repo, "dev", changed)
    with pytest.raises(EvaluateError, match=r"dev\.jsonl이\(가\) 이 실행을 시작할 때의 파일과 다릅니다"):
        read_run("dev")
    with pytest.raises(EvaluateError, match="시작할 때의 파일과 다릅니다"):  # 검색을 돌리는 사이에 바뀐 것도 막는다
        write_run(
            "dev-2",
            started,
            methods=settings("keyword"),
            laws=LAWS,
            packages={},
            rankings=rankings_of(("keyword",)),
            overlaps=overlaps_of(changed),
        )
    assert {name.partition("_")[0] for name in saved(repo)} == {"dev"}


def test_missing_or_broken_files_are_told(repo: Path) -> None:
    with pytest.raises(EvaluateError, match=r"조건 파일이 없습니다: .*dev_conditions\.json"):
        read_run("dev")
    save_run("dev", rankings_of(), QUESTIONS)
    path = run_file("dev", runs.OVERLAPS)
    good = path.read_text(encoding="utf-8")
    first = json.loads(good.split("\n")[0])
    for wrong in ({"shared": 9}, {"shared": -1}, {"jo": "7"}, {"words": "4"}):
        path.write_text(json.dumps({**first, **wrong}) + "\n", encoding="utf-8")
        with pytest.raises(EvaluateError, match="1번째 줄을 읽지 못했습니다"):
            read_run("dev")
    path.unlink()
    with pytest.raises(EvaluateError, match="겹치는 정도를 적은 파일이 없습니다"):
        read_run("dev")


@pytest.mark.parametrize("wrong", [{"effective": "2026.1.2"}, {"name": ""}, {"articles": 0}])
def test_law_needs_its_date_name_and_size(wrong: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        Law(**{"law_id": "000001", "name": "가상주택법", "effective": "2026-01-02", "articles": 60, **wrong})
