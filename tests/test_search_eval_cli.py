"""법령 검색을 채점하는 명령: 확인하고 채점해 결과를 쓰는 것과, 멈춰야 할 때 아무것도 쓰지 않는 것."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fake_search import COMMIT, question, ranking, save_questions, save_run, use_folder_as_repository

from real_estate_qa_agent.search_eval import TEST_METHODS
from real_estate_qa_agent.search_eval import __main__ as cli
from real_estate_qa_agent.search_eval.rankings import Ranking

QUESTIONS = [question(1, "1:7"), question(2, "1:3-2", "2:10"), question(3, "2:1", source="molit")]


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = use_folder_as_repository(tmp_path, monkeypatch)
    monkeypatch.setattr(cli, "git_state", lambda *, outside: {"results": ("b" * 40, False)}[outside])
    for split in ("dev", "test"):
        save_questions(folder, split, QUESTIONS)
    return folder


def rankings_of() -> list[Ranking]:
    """첫째 문항의 정답은 1번째, 셋째 문항의 정답은 11번째에 있다."""
    return [ranking(asked, method, {1: "1:7", 11: "2:1"}) for method in TEST_METHODS for asked in QUESTIONS]


def results(repo: Path) -> dict[str, bytes]:
    folder = repo / "results" / "v0.4"
    return {path.name: path.read_bytes() for path in folder.iterdir()} if folder.is_dir() else {}


@pytest.mark.parametrize("name", ["dev", "test"])
def test_run_is_graded(repo: Path, name: str, capsys: pytest.CaptureFixture[str]) -> None:
    save_run(name, rankings_of(), QUESTIONS)
    before = results(repo)
    assert cli.main(["grade", name]) == 0
    written = results(repo)
    assert written.keys() - before.keys() == {f"{name}_grades.jsonl", f"{name}_summary.md"}
    assert {path: written[path] for path in before} == before  # 순위는 그대로다
    assert not any(b"\r" in content for content in written.values())
    lines = [json.loads(line) for line in written[f"{name}_grades.jsonl"].decode().splitlines()]
    assert [(line["method"], line["question_id"]) for line in lines] == [
        (method, asked.id) for method in TEST_METHODS for asked in QUESTIONS
    ]
    assert [(line["found"]["10"], line["found"]["20"]) for line in lines[:3]] == [(1, 1), (0, 0), (0, 1)]
    summary = written[f"{name}_summary.md"].decode()
    assert summary.startswith(f"# 법령 검색의 채점: {name}\n") and summary.endswith("|\n")
    assert f"- 채점한 커밋: {'b' * 40}\n" in summary and COMMIT in summary
    printed = capsys.readouterr().err
    assert "가짜 순위 시험을 지났습니다(3문항)" in printed
    assert "recall@10: 키워드 33.3%, 임베딩 33.3%, 하이브리드 33.3%, RRF 33.3%" in printed
    assert "가상의 질문" not in printed


def test_grading_again_replaces_the_grades(repo: Path) -> None:
    save_run("dev", rankings_of(), QUESTIONS)
    assert cli.main(["grade", "dev"]) == 0
    first = results(repo)
    (repo / "results" / "v0.4" / "dev_grades.jsonl").write_text("옛것", encoding="utf-8")
    assert cli.main(["grade", "dev"]) == 0
    assert results(repo)["dev_grades.jsonl"] == first["dev_grades.jsonl"]


def test_check_needs_only_the_questions(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """시험을 돌리기 전에 그 질문 파일로 채점기를 확인한다. 아무것도 쓰지 않는다."""
    for split in ("dev", "test"):
        assert cli.main(["check", split]) == 0
    printed = capsys.readouterr()
    assert printed.err.count("가짜 순위 시험을 지났습니다(3문항)") == 2
    assert "가상의 질문" not in printed.err + printed.out and results(repo) == {}


def test_broken_grader_grades_nothing(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    save_run("test", rankings_of(), QUESTIONS)
    before = results(repo)
    asked: list[list[str]] = []
    monkeypatch.setattr(cli, "selfcheck", lambda given: asked.append([one.id for one in given]) or ["어긋난 것."])
    assert cli.main(["grade", "test"]) == 1 and cli.main(["check", "test"]) == 1
    assert asked == [[one.id for one in QUESTIONS]] * 2  # 채점할 질문으로 시험한다
    assert results(repo) == before
    assert "가짜 순위 시험에서 어긋난 것이 1개입니다. 어긋난 것." in capsys.readouterr().err


def test_run_that_does_not_exist_is_told(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["grade", "test"]) == 1 and cli.main(["grade", "final"]) == 1
    printed = capsys.readouterr().err
    assert "조건 파일이 없습니다" in printed and "dev나 test로 시작하고" in printed
    assert results(repo) == {}


def test_missing_question_file_is_told(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (repo / "questions" / "v0.4" / "test.jsonl").unlink()
    assert cli.main(["check", "test"]) == 1
    assert "질문 파일이 없습니다" in capsys.readouterr().err


@pytest.mark.parametrize("argv", [[], ["check"], ["check", "v0.3"], ["grade"], ["run", "test"]])
def test_wrong_arguments_are_refused(argv: list[str]) -> None:
    with pytest.raises(SystemExit) as stopped:
        cli.main(argv)
    assert stopped.value.code == 2
