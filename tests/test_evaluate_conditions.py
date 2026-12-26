"""실행의 조건 파일 시험: 무엇을 적는지, 무엇이 달라지면 이어 하지 않는지."""

from __future__ import annotations

import subprocess
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from fake_set import small_set

from real_estate_qa_agent import model as model_settings
from real_estate_qa_agent import paths
from real_estate_qa_agent.errors import EvaluateError
from real_estate_qa_agent.evaluate import REPEATS, SETS, conditions, pick
from real_estate_qa_agent.evaluate.conditions import (
    build_conditions,
    git_state,
    open_run,
    questions_sha256,
    read_conditions,
)
from real_estate_qa_agent.prompt import load_prompt
from real_estate_qa_agent.records import append_record
from real_estate_qa_agent.report import KST
from real_estate_qa_agent.sqltool import SqlLimits

COMMIT = "a" * 40


@pytest.fixture
def clean_git(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(conditions, "git_state", lambda: (COMMIT, False))


def built(tmp_path: Path, set_name: str = "dev", **changes: Any) -> dict[str, Any]:
    path = tmp_path / "questions.jsonl"
    if not path.exists():
        path.write_text("가짜 문항 파일\n", encoding="utf-8")
    kwargs: dict[str, Any] = {
        "set_name": set_name,
        "questions_file": path,
        "questions": small_set(),
        "repeats": 1,
        "model": "claude-opus-5-6",
        "limits": SqlLimits(),
        "prompt": load_prompt(),
        "server": "18.7",
        "now": datetime(2026, 12, 22, 9, 30, tzinfo=KST),
    }
    return build_conditions(**(kwargs | changes))


# ---- 세트


def test_sets_and_default_repeats() -> None:
    """시험 세트만 test 파일을 읽고, 시험은 세 번 돈다(결정 8)."""
    assert SETS == {"pilot": "dev", "dev": "dev", "test": "test"}
    assert REPEATS == {"pilot": 1, "dev": 1, "test": 3}


def test_pilot_takes_the_first_question_of_each_category() -> None:
    questions = small_set()
    assert [question.id for question in pick("pilot", questions)] == ["A01", "B01", "D01", "F01"]
    assert pick("dev", questions) == pick("test", questions) == questions


# ---- 적는 것


def test_conditions_hold_what_the_numbers_depend_on(tmp_path: Path, clean_git: None) -> None:
    written = built(tmp_path)
    same = written["same"]
    assert same["question_ids"] == ["A01", "A02", "B01", "D01", "F01", "F08"]
    assert (same["set"], same["repeats"], same["model"], same["postgresql"]) == ("dev", 1, "claude-opus-5-6", "18.7")
    assert (same["effort"], same["max_tokens"], same["max_retries"], same["timeout_s"]) == ("medium", 8_192, 2, 600.0)
    assert (same["prompt_version"], same["prompt_sha256"]) == (load_prompt().version, load_prompt().sha256)
    assert same["sql_limits"]["max_calls"] == 6
    assert set(same["packages"]) == {
        "python",
        "langgraph",
        "langchain-core",
        "langchain-anthropic",
        "anthropic",
        "psycopg",
    }
    assert written["noted"]["made_at"] == "2026-12-22T09:30:00+09:00"
    assert (written["noted"]["commit"], written["noted"]["uncommitted"]) == (COMMIT, False)


def test_same_file_with_windows_line_ends_has_the_same_hash(tmp_path: Path) -> None:
    unix, windows = tmp_path / "unix", tmp_path / "windows"
    unix.write_bytes("가\n나\n".encode())
    windows.write_bytes("가\r\n나\r\n".encode())
    assert questions_sha256(unix) == questions_sha256(windows)


def test_only_the_test_set_is_tied_to_a_commit(tmp_path: Path, clean_git: None) -> None:
    assert "commit" not in built(tmp_path)["same"]
    assert built(tmp_path, "test")["same"]["commit"] == COMMIT


@pytest.mark.parametrize("state", [(COMMIT, True), (None, True)])
def test_test_set_needs_a_clean_commit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, state: tuple) -> None:
    monkeypatch.setattr(conditions, "git_state", lambda: state)
    with pytest.raises(EvaluateError, match="커밋하지 않은 변경이 없는 저장소에서만"):
        built(tmp_path, "test")
    assert built(tmp_path, "dev")["noted"]["uncommitted"] is True  # dev는 적어만 두고 시작한다


def test_any_set_that_asks_test_questions_is_tied_to_a_commit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """v0.3에서는 v0.2의 시험 문항도 다른 이름의 세트로 묻는다. 이름이 test가 아니어도 같은 조건을 건다."""
    monkeypatch.setitem(SETS, "v0.2-test", SETS["test"])
    monkeypatch.setattr(conditions, "git_state", lambda: (COMMIT, False))
    assert built(tmp_path, "v0.2-test")["same"]["commit"] == COMMIT
    monkeypatch.setattr(conditions, "git_state", lambda: (COMMIT, True))
    with pytest.raises(EvaluateError, match="커밋하지 않은 변경이 없는 저장소에서만"):
        built(tmp_path, "v0.2-test")


# ---- 이어 하기


def begin(folder: Path, conditions: dict[str, Any]) -> None:
    """실행을 시작해 기록 한 줄을 남긴다."""
    open_run(folder, conditions)
    append_record(folder / "records.jsonl", {"cost_usd": 0})


def test_run_continues_only_under_the_same_conditions(tmp_path: Path, clean_git: None) -> None:
    folder = tmp_path / "runs" / "dev-1"
    first = built(tmp_path)
    begin(folder, first)
    assert read_conditions(folder) == first
    later = built(tmp_path, now=datetime(2026, 12, 25, tzinfo=KST))
    open_run(folder, later)
    assert read_conditions(folder) == first  # 처음에 쓴 조건 파일은 그대로 둔다


def changed_prompt() -> dict[str, Any]:
    return {"prompt": replace(load_prompt(), body=load_prompt().body + "\n한 줄 더")}


@pytest.mark.parametrize(
    ("change", "name"),
    [
        ({"set_name": "pilot"}, "set"),
        ({"questions": small_set()[:-1]}, "question_ids"),
        ({"repeats": 2}, "repeats"),
        ({"model": "claude-haiku-5-5"}, "model"),
        ({"limits": SqlLimits(max_calls=8)}, "sql_limits"),
        (changed_prompt(), "prompt_sha256"),
        ({"server": "18.8"}, "postgresql"),
    ],
)
def test_any_changed_condition_stops_the_run(tmp_path: Path, clean_git: None, change: dict, name: str) -> None:
    folder = tmp_path / "dev-1"
    begin(folder, built(tmp_path))
    with pytest.raises(EvaluateError, match=rf"dev-1은\(는\) 이미 있는 실행이고 .*\b{name}: 처음 "):
        open_run(folder, built(tmp_path, **change))


@pytest.mark.parametrize(
    ("setting", "value", "name"),
    [("EFFORT", "high", "effort"), ("MAX_TOKENS", 16_000, "max_tokens"), ("TIMEOUT_S", 60.0, "timeout_s")],
)
def test_changed_model_settings_stop_the_run(
    tmp_path: Path, clean_git: None, monkeypatch: pytest.MonkeyPatch, setting: str, value: object, name: str
) -> None:
    begin(tmp_path / "dev-1", built(tmp_path))
    monkeypatch.setattr(model_settings, setting, value)
    with pytest.raises(EvaluateError, match=f"{name}: 처음 "):
        open_run(tmp_path / "dev-1", built(tmp_path))


@pytest.mark.parametrize(
    ("name", "value", "told"),
    [
        ("tool_spec", lambda limits: {"name": "sql", "description": "고친 설명"}, "tool_sha256"),
        ("ANSWER_SCHEMA", {"type": "object"}, "schema_sha256"),
    ],
)
def test_changed_tool_or_answer_schema_stops_the_run(
    tmp_path: Path, clean_git: None, monkeypatch: pytest.MonkeyPatch, name: str, value: object, told: str
) -> None:
    begin(tmp_path / "dev-1", built(tmp_path))
    monkeypatch.setattr(conditions, name, value)
    with pytest.raises(EvaluateError, match=f"{told}: 처음 "):
        open_run(tmp_path / "dev-1", built(tmp_path))


def test_condition_that_the_first_run_did_not_write_stops_the_run(tmp_path: Path, clean_git: None) -> None:
    """코드가 조건을 하나 더 적게 되면, 그 전에 시작한 실행은 그 조건이 무엇이었는지 알 수 없다."""
    first = built(tmp_path)
    del first["same"]["effort"]
    begin(tmp_path / "dev-1", first)
    with pytest.raises(EvaluateError, match="effort: 처음 None, 지금 'medium'"):
        open_run(tmp_path / "dev-1", built(tmp_path))


def test_changed_question_file_stops_the_run(tmp_path: Path, clean_git: None) -> None:
    begin(tmp_path / "dev-1", built(tmp_path))
    (tmp_path / "questions.jsonl").write_text("고친 문항 파일\n", encoding="utf-8")
    with pytest.raises(EvaluateError, match="questions_sha256: 처음 "):
        open_run(tmp_path / "dev-1", built(tmp_path))


def test_new_commit_stops_a_test_run_but_not_a_dev_run(
    tmp_path: Path, clean_git: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("dev", "test"):
        begin(tmp_path / name, built(tmp_path, name))
    monkeypatch.setattr(conditions, "git_state", lambda: ("b" * 40, False))
    open_run(tmp_path / "dev", built(tmp_path, "dev"))
    with pytest.raises(EvaluateError, match="commit: 처음 "):
        open_run(tmp_path / "test", built(tmp_path, "test"))


def test_run_that_left_no_record_takes_the_new_conditions(tmp_path: Path, clean_git: None) -> None:
    """모델을 부르기 전에 멈춘 실행이다. 섞일 기록이 없으므로 같은 이름으로 다시 시작할 수 있다."""
    open_run(tmp_path / "dev-1", built(tmp_path))
    later = built(tmp_path, repeats=2)
    open_run(tmp_path / "dev-1", later)
    assert read_conditions(tmp_path / "dev-1") == later


def test_records_without_conditions_are_not_a_run(tmp_path: Path, clean_git: None) -> None:
    append_record(tmp_path / "ask" / "records.jsonl", {"cost_usd": 0})
    with pytest.raises(EvaluateError, match="조건 파일이 없습니다"):
        open_run(tmp_path / "ask", built(tmp_path))


# ---- 저장소의 상태


def git(folder: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=folder, check=True, capture_output=True, text=True).stdout.strip()


def commit_file(folder: Path, text: str = "1") -> str:
    """folder의 저장소에 파일 하나를 커밋하고 그 커밋을 돌려준다."""
    (folder / "file").write_text(text, encoding="utf-8")
    git(folder, "add", "file")
    author = ("-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false")
    git(folder, *author, "commit", "-qm", "1")
    return git(folder, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """임시 폴더를 저장소 맨 위로 삼는다(paths.repo_root). git_state는 명령을 돌린 폴더가 아니라 이 폴더를 본다."""
    monkeypatch.setattr(paths, "repo_root", lambda: tmp_path)
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))
    return tmp_path


def test_git_state_tells_the_commit_and_whether_anything_is_uncommitted(repo: Path) -> None:
    assert git_state() == (None, True)  # 저장소가 아니다
    git(repo, "init", "-q")
    assert git_state() == (None, True)  # 커밋이 없다
    commit = commit_file(repo)
    assert git_state() == (commit, False)
    (repo / "file").write_text("2", encoding="utf-8")
    assert git_state() == (commit, True)
    git(repo, "checkout", "-q", "file")
    (repo / "새 파일").write_text("", encoding="utf-8")  # 추적하지 않는 파일도 커밋에 없는 것이다
    assert git_state() == (commit, True)


def test_changes_in_one_folder_can_be_left_out(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """채점 결과를 results/에 쓴 뒤에 다시 채점해도, 코드가 그대로면 커밋하지 않은 변경으로 적지 않는다."""
    git(repo, "init", "-q")
    commit = commit_file(repo)
    (repo / "results" / "v0.3").mkdir(parents=True)
    (repo / "results" / "v0.3" / "새 결과").write_text("", encoding="utf-8")
    (repo / "docs").mkdir()
    for folder in (repo, repo / "docs"):  # 저장소의 어느 폴더에서 돌려도 같다
        monkeypatch.chdir(folder)
        assert git_state() == (commit, True)  # 시험 세트를 시작할 때 보는 것은 그대로 모든 변경이다
        assert git_state(outside="results") == (commit, False)
    (repo / "results_2").write_text("", encoding="utf-8")
    assert git_state(outside="results") == (commit, True)
    (repo / "results_2").unlink()
    (repo / "file").write_text("2", encoding="utf-8")
    assert git_state(outside="results") == (commit, True)


def test_git_state_is_of_this_repository_wherever_the_command_runs(
    repo: Path, tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """v0.2까지는 명령을 돌린 폴더에서 git을 돌렸다. 다른 저장소에서 돌리면 그 저장소의 커밋이 실행의 조건으로 적혔다."""
    git(repo, "init", "-q")
    commit = commit_file(repo)
    other = tmp_path_factory.mktemp("other_project")
    git(other, "init", "-q")
    assert commit_file(other, "다른 과제의 파일") != commit
    (other / "새 파일").write_text("", encoding="utf-8")  # 그 저장소에는 커밋하지 않은 변경도 있다
    for folder in (other, tmp_path_factory.mktemp("not_a_repository")):
        monkeypatch.chdir(folder)
        assert git_state() == (commit, False)
        assert git_state(outside="results") == (commit, False)


def test_commit_of_an_enclosing_repository_is_not_taken(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """맨 위 폴더가 저장소가 아닌데 다른 저장소의 아래에 놓여 있으면 git은 바깥 저장소의 커밋을 알려 준다.

    풀어 놓은 사본이 그런 경우다. 그 커밋은 이 코드의 것이 아니므로 커밋을 모르는 것으로 적는다.
    """
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))
    git(tmp_path, "init", "-q")
    commit = commit_file(tmp_path)
    (tmp_path / "copy").mkdir()
    monkeypatch.setattr(paths, "repo_root", lambda: tmp_path / "copy")
    assert git_state() == (None, True)
    assert git_state(outside="results") == (None, True)
    monkeypatch.setattr(paths, "repo_root", lambda: tmp_path)  # 견줄 것: 바깥 폴더가 맨 위면 그 커밋을 적는다
    assert git_state() == (commit, False)


def test_missing_git_counts_as_uncommitted(monkeypatch: pytest.MonkeyPatch) -> None:
    def missing(*args: object, **kwargs: object) -> None:
        raise FileNotFoundError("git")

    monkeypatch.setattr(conditions.subprocess, "run", missing)
    assert git_state() == (None, True)
