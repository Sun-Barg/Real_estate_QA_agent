"""평가의 명령줄 시험: run, grade, check, compare를 실제 DB와 가짜 모델로 끝까지 돌린다.

문항 파일은 임시 폴더에 쓴 작은 세트(fake_set.py)다. 저장소의 questions/ 아래는 읽지 않는다.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import anthropic
import httpx2
import pytest
from conftest import AgentDb
from fake_set import small_set
from fakes import FAKE_KEY, FAKE_MODEL_KEY, FAKE_OTHER_MODEL_KEY
from langchain_core.messages import AIMessage
from psycopg import sql

from real_estate_qa_agent import db, paths, scope
from real_estate_qa_agent.evaluate import __main__ as cli
from real_estate_qa_agent.evaluate import conditions
from real_estate_qa_agent.evaluate.selfcheck import ScriptModel, make_trials
from real_estate_qa_agent.model import DEFAULT_MODEL
from real_estate_qa_agent.prompt import available_versions, load_prompt
from real_estate_qa_agent.questions import questions_dir, questions_path
from real_estate_qa_agent.questions.spec import dump_questions
from real_estate_qa_agent.records import TOTAL_LIMIT_USD, TOTAL_NAME, append_record, read_records
from real_estate_qa_agent.sqltool import SqlLimits

RUN = ["run", "dev-1", "--set", "dev", "--repeats", "1", "--max-usd", "5"]


class Oracle:
    """정답을 내는 가짜 모델. failures에 적은 순번의 요청에서는 예외를 낸다."""

    def __init__(self, failures: dict[int, BaseException] | None = None) -> None:
        scripts = make_trials(small_set())[0].scripts
        self._inner = ScriptModel({question.question: scripts[question.id] for question in small_set()})
        self.failures = failures or {}
        self.requests = 0

    def invoke(self, messages: Sequence[Any], /) -> AIMessage:
        self.requests += 1
        if self.requests in self.failures:
            raise self.failures[self.requests]
        reply = self._inner.invoke(messages)
        reply.response_metadata["usage"] = {"input_tokens": 2_500, "output_tokens": 0}  # 0.01달러
        return reply


class Factory:
    """build_model 자리에 끼운다."""

    def __init__(self, model: Any = None) -> None:
        self.model = model or Oracle()
        self.calls: list[tuple[str | None, dict[str, Any]]] = []

    def __call__(self, api_key: str | None, **kwargs: Any) -> Any:
        self.calls.append((api_key, kwargs))
        return self.model


def api_error(status: int, message: str = "가짜 오류") -> anthropic.APIStatusError:
    request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    return anthropic.APIStatusError(message, response=httpx2.Response(status, request=request), body=None)


@pytest.fixture
def bench(agent_env: AgentDb, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """작은 세트가 든 문항 폴더와, 그 문항으로 돌 수 있게 맞춘 환경. v0.3 세트의 문항 폴더를 돌려준다.

    v0.2 세트의 폴더에는 같은 문항에서 하나를 뺀 것이 들어 있다. 어느 세트를 읽었는지는 문항 수로 안다.
    """
    folder = tmp_path / "questions"
    for version, questions in (("v0.2", small_set()[:-1]), ("v0.3", small_set())):
        (folder / version).mkdir(parents=True)
        for split in ("dev", "test"):
            dump_questions(questions_path(folder / version, split), questions)
    monkeypatch.setattr(cli, "questions_dir", lambda version: folder / version)
    monkeypatch.setattr(scope, "scope_mismatches", lambda conn: [])  # 임시 스키마에는 거래가 없다
    monkeypatch.setattr(conditions, "git_state", lambda: ("a" * 40, False))
    # 채점할 때는 results/에서 달라진 것을 빼고 본다.
    monkeypatch.setattr(cli, "git_state", lambda *, outside: {"results": ("b" * 40, False)}[outside])
    return folder / "v0.3"


def refused(argv: list[str], capsys: pytest.CaptureFixture[str]) -> str:
    """모델을 만들기 전에 1로 끝나는지 보고, 화면에 찍힌 글을 돌려준다."""
    factory = Factory()
    assert cli.main(argv, model_factory=factory) == 1
    assert factory.calls == []
    return capsys.readouterr().err


# ---- run과 grade


def test_run_then_grade(bench: Path, runs_dir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    factory = Factory()
    assert cli.main(RUN, model_factory=factory) == 0
    assert factory.calls == [(FAKE_MODEL_KEY, {"limits": SqlLimits(), "model": DEFAULT_MODEL})]
    said = capsys.readouterr().err
    assert "실행 dev-1: dev 세트 6문항 × 1회 = 6번, 남은 것 6번. 쓴 돈은 이 실행 0.00/5달러" in said
    assert "가짜 답 시험을 지났습니다. 정답 6번은 모두 맞고" in said
    assert "[6/6] F08 1회차: 답" in said and "evaluate grade dev-1" in said

    folder = runs_dir / "dev-1"
    records = read_records(folder / "records.jsonl")
    assert [record["question_id"] for record in records] == ["A01", "A02", "B01", "D01", "F01", "F08"]
    assert {(record["commit"], record["uncommitted"]) for record in records} == {("a" * 40, False)}

    append_record(runs_dir / "ask" / "records.jsonl", {"cost_usd": 1.5})
    assert cli.main(["grade", "dev-1"], model_factory=factory) == 0
    assert len(factory.calls) == 1  # 채점은 모델을 만들지 않는다
    assert "6번을 채점해 6번 맞았습니다." in capsys.readouterr().err
    grades = [json.loads(line) for line in (folder / "grades.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [(line["question_id"], line["correct"]) for line in grades] == [(r["question_id"], True) for r in records]
    assert [line["grounding"] for line in grades] == ["exact", "rounded", "rounded", "exact", None, None]
    summary = (folder / "summary.md").read_text(encoding="utf-8")
    assert summary.startswith("# 평가 결과: dev-1\n") and "| **표까지 채점한 문항** | 4 | 4 | 100.0% | 0 |" in summary
    assert f"- 실행한 커밋: {'a' * 40}\n- 채점한 커밋: {'b' * 40}\n" in summary
    assert "이 실행에 쓴 돈은 모두 0.1100달러입니다" in summary
    # ask에 쓴 1.5달러까지
    assert f"{paths.RUN_VERSION}에 지금까지 쓴 돈은 1.61달러이고 상한은 {TOTAL_LIMIT_USD}달러입니다." in summary
    # 비용 어림에 보이는 실행의 크기는 세트의 문항 수와 기본 회차에서 나온다. 시범은 어림해 보일 실행이 아니다.
    assert re.findall(r"^- (\S+ 세트 .*?), ", summary, re.MULTILINE) == [
        "dev 세트 6문항 × 3회: 0.0183달러 × 18 = 0.33달러",
        "test 세트 6문항 × 3회: 0.0183달러 × 18 = 0.33달러",
        "v0.2-dev 세트 5문항 × 3회: 0.0183달러 × 15 = 0.28달러",
        "v0.2-test 세트 5문항 × 1회: 0.0183달러 × 5 = 0.09달러",
    ]


def test_screen_never_shows_a_question_or_an_answer(bench: Path, capsys: pytest.CaptureFixture[str]) -> None:
    for argv in (RUN, ["grade", "dev-1"], ["check"]):
        assert cli.main(argv, model_factory=Factory()) == 0
    printed = capsys.readouterr()
    for secret in ("질문 글", "가온타운", "1234", "SELECT"):
        assert secret not in printed.out + printed.err


def test_same_command_picks_up_where_it_stopped(
    bench: Path, runs_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    stopping = Factory(Oracle({4: api_error(401)}))  # 둘째 문항의 둘째 요청
    assert cli.main(RUN, model_factory=stopping) == 1
    said = capsys.readouterr().err
    assert "멈췄습니다: 모델 키가 맞지 않습니다(401)" in said and "같은 명령을 다시 돌리면 남은 것부터 잇습니다" in said
    assert cli.main(["grade", "dev-1"]) == 0
    assert "**아직 5번이 남은 실행입니다." in (runs_dir / "dev-1" / "summary.md").read_text(encoding="utf-8")

    capsys.readouterr()
    again = Factory()
    assert cli.main(RUN, model_factory=again) == 0
    said = capsys.readouterr().err
    assert f"남은 것 5번. 쓴 돈은 이 실행 0.03/5달러, {TOTAL_NAME} 0.03/{TOTAL_LIMIT_USD}달러" in said
    assert again.model.requests == 9  # 남은 다섯 문항: SQL을 쓰는 넷은 두 번, F01은 한 번
    done = Factory()
    assert cli.main(RUN, model_factory=done) == 0
    assert done.calls == []  # 다 돌았으면 모델을 만들지도 않는다


def test_run_that_stopped_at_the_first_question_can_be_graded(
    bench: Path, runs_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(RUN, model_factory=Factory(Oracle({1: api_error(401, "가짜 오류\ud800")}))) == 1
    capsys.readouterr()
    assert cli.main(["grade", "dev-1"]) == 0
    assert "시도로 센 기록이 없어 채점한 것이 없습니다." in capsys.readouterr().err
    summary = (runs_dir / "dev-1" / "summary.md").read_text(encoding="utf-8")
    assert "**채점한 실행이 없습니다. 기록 1줄은" in summary
    # UTF-8로 쓸 수 없는 글자는 풀어 적는다. 그 글자 때문에 요약을 쓰지 못하고 끝나지 않는다.
    assert "- 모델 키가 맞지 않습니다(401): APIStatusError: 가짜 오류\\ud800\n" in summary
    assert (runs_dir / "dev-1" / "grades.jsonl").read_bytes() == b""


def test_every_set_reads_its_own_file_and_repeats(
    bench: Path, runs_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """세트의 이름이 문항 파일(판과 dev·시험)과 회차를 고른다. 채점도 그 파일을 읽고, 요약에 질문 세트의 판을 적는다."""
    v02 = bench.parent / "v0.2"
    for name, path, version, size, repeats in (
        ("pilot", questions_path(bench, "dev"), "v0.3", 4, 1),
        ("dev", questions_path(bench, "dev"), "v0.3", 6, 3),
        ("test", questions_path(bench, "test"), "v0.3", 6, 3),
        ("v0.2-dev", questions_path(v02, "dev"), "v0.2", 5, 3),
        ("v0.2-test", questions_path(v02, "test"), "v0.2", 5, 1),
    ):
        path.write_text(path.read_text(encoding="utf-8").replace('"시험용"', f'"{name}"'), encoding="utf-8")
        assert cli.main(["run", name, "--set", name, "--max-usd", "9"], model_factory=Factory()) == 0
        assert f"{name} 세트 {size}문항 × {repeats}회 = {size * repeats}번" in capsys.readouterr().err
        same = json.loads((runs_dir / name / "conditions.json").read_text(encoding="utf-8"))["same"]
        assert (same["set"], same["questions_sha256"]) == (name, conditions.questions_sha256(path))
        assert cli.main(["grade", name]) == 0
        summary = (runs_dir / name / "summary.md").read_text(encoding="utf-8")
        assert f"- 세트: {name}(질문 세트 {version}), {size}문항 × {repeats}회 = {size * repeats}번 " in summary
        assert ("## 통과 기준" in summary, "| 통과 |" in summary) == (path.name == "test.jsonl", name == "v0.2-test")


def test_limit_of_the_run_is_what_the_command_says(bench: Path, capsys: pytest.CaptureFixture[str]) -> None:
    argv = ["run", "dev-1", "--set", "dev", "--max-usd"]
    assert cli.main([*argv, "1.02"], model_factory=Factory()) == 1
    said = capsys.readouterr().err
    # 0.02달러를 쓴 첫 문항 뒤에 1.00달러가 남아 둘째까지 시작하고, 0.04달러에서 멈춘다.
    assert "이 실행의 상한 1.02달러까지 1달러가 남지 않았습니다(쓴 돈 0.04달러)" in said
    assert cli.main([*argv, "2"], model_factory=Factory()) == 0


def test_money_spent_elsewhere_counts(bench: Path, runs_dir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    spent = float(TOTAL_LIMIT_USD) - 0.5
    append_record(runs_dir / "ask" / "records.jsonl", {"cost_usd": spent})
    factory = Factory()
    assert cli.main(RUN, model_factory=factory) == 1
    said = capsys.readouterr().err
    assert f"{TOTAL_NAME}의 상한 {TOTAL_LIMIT_USD}달러까지 1달러가 남지 않았습니다(쓴 돈 {spent:.2f}달러)" in said
    assert factory.model.requests == 0


def test_keys_never_reach_the_records(bench: Path, runs_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    class Leaking(Oracle):
        """답 글에 키 둘을 적는다."""

        def invoke(self, messages: Sequence[Any], /) -> AIMessage:
            reply = super().invoke(messages)
            for block in reply.content:
                block["text"] = block["text"].replace("가짜 답", f"{FAKE_MODEL_KEY} {FAKE_KEY}")
            return reply

    monkeypatch.setenv("DATA_GO_KR_SERVICE_KEY", FAKE_KEY)
    assert cli.main(RUN, model_factory=Factory(Leaking())) == 0
    text = (runs_dir / "dev-1" / "records.jsonl").read_text(encoding="utf-8")
    assert "*** ***" in text and FAKE_MODEL_KEY not in text and FAKE_KEY not in text


def test_repeats_and_model_can_be_given(bench: Path, runs_dir: Path) -> None:
    class Sonnet(Oracle):
        def invoke(self, messages: Sequence[Any], /) -> AIMessage:
            reply = super().invoke(messages)
            reply.response_metadata["model"] = "claude-sonnet-5-6"
            return reply

    factory = Factory(Sonnet())
    assert cli.main([*RUN, "--repeats", "2", "--model", "claude-sonnet-5-6"], model_factory=factory) == 0
    assert factory.calls[0][1]["model"] == "claude-sonnet-5-6"
    records = read_records(runs_dir / "dev-1" / "records.jsonl")
    assert len(records) == 12 and records[0]["cost_usd"] == 0.01  # 2,500토큰 두 번, 100만에 2달러


# ---- 시스템 프롬프트의 판 고르기(v0.3)


class Listening(Oracle):
    """요청마다 받은 시스템 프롬프트의 글을 적어 둔다."""

    def __init__(self, failures: dict[int, BaseException] | None = None) -> None:
        super().__init__(failures)
        self.heard: list[str] = []

    def invoke(self, messages: Sequence[Any], /) -> AIMessage:
        (block,) = messages[0].content
        self.heard.append(block["text"])
        return super().invoke(messages)


def prompt_in_the_conditions(folder: Path) -> tuple[int, str]:
    same = json.loads((folder / "conditions.json").read_text(encoding="utf-8"))["same"]
    return same["prompt_version"], same["prompt_sha256"]


def test_older_prompt_version_can_be_chosen(bench: Path, runs_dir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """고른 판의 글이 모델에게 가고, 그 판이 화면, 조건, 기록, 요약에 적힌다."""
    older = load_prompt(2)  # 가장 옛 판도 가장 새 판도 아닌 것
    assert 2 not in (min(available_versions()), max(available_versions()))
    model = Listening()
    assert cli.main([*RUN, "--prompt-version", "2"], model_factory=Factory(model)) == 0
    assert f"시스템 프롬프트는 판 2입니다(해시 {older.sha256[:12]})." in capsys.readouterr().err
    assert model.heard and set(model.heard) == {older.body}

    folder = runs_dir / "dev-1"
    assert prompt_in_the_conditions(folder) == (2, older.sha256)
    records = read_records(folder / "records.jsonl")
    assert {(record["prompt_version"], record["prompt_sha256"]) for record in records} == {(2, older.sha256)}
    assert cli.main(["grade", "dev-1"]) == 0  # 채점은 판을 묻지 않는다. 실행의 조건에서 읽는다
    summary = (folder / "summary.md").read_text(encoding="utf-8")
    assert f"- 시스템 프롬프트: 판 2 (해시 {older.sha256[:12]})\n" in summary


def test_newest_prompt_version_is_used_when_none_is_given(
    bench: Path, runs_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    newest = load_prompt(max(available_versions()))
    model = Listening()
    assert cli.main(RUN, model_factory=Factory(model)) == 0
    assert f"시스템 프롬프트는 판 {newest.version}입니다(해시 {newest.sha256[:12]})." in capsys.readouterr().err
    assert model.heard and set(model.heard) == {newest.body}
    assert prompt_in_the_conditions(runs_dir / "dev-1") == (newest.version, newest.sha256)
    # 가장 새 판을 번호로 적은 것도 같은 실행이다. 다 돌았으므로 모델을 만들지 않고 끝난다.
    done = Factory()
    assert cli.main([*RUN, "--prompt-version", str(newest.version)], model_factory=done) == 0
    assert done.calls == []


def test_run_is_not_continued_with_another_prompt_version(
    bench: Path, runs_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """판을 적지 않고 이으면 가장 새 판이 된다. 한 실행에 두 판의 답이 섞이지 않게 시작하지 않는다."""
    chosen = [*RUN, "--prompt-version", "2"]
    assert cli.main(chosen, model_factory=Factory(Oracle({4: api_error(401)}))) == 1  # 둘째 문항에서 멈춘다
    records = runs_dir / "dev-1" / "records.jsonl"
    kept = records.read_bytes()
    capsys.readouterr()
    said = refused(RUN, capsys)
    assert "조건이 처음과 다릅니다" in said and f"prompt_version: 처음 2, 지금 {load_prompt().version}" in said
    assert "시스템 프롬프트는 판" not in said  # 돌리지 않을 실행의 판을 돌리는 것처럼 알리지 않는다
    assert "prompt_version: 처음 2, 지금 1" in refused([*RUN, "--prompt-version", "1"], capsys)
    assert records.read_bytes() == kept and prompt_in_the_conditions(runs_dir / "dev-1")[0] == 2

    again = Listening()
    assert cli.main(chosen, model_factory=Factory(again)) == 0  # 처음과 같은 판을 적으면 잇는다
    assert again.heard and set(again.heard) == {load_prompt(2).body}
    assert {record["prompt_version"] for record in read_records(records)} == {2}


@pytest.mark.parametrize("value", ["0", "99", "-1", "2.0", "셋", "v2", ""])
def test_prompt_version_that_is_not_kept_is_refused(value: str, runs_dir: Path) -> None:
    with pytest.raises(SystemExit) as caught:
        cli.main([*RUN, "--prompt-version", value], model_factory=Factory())
    assert caught.value.code == 2 and not runs_dir.exists()


@pytest.mark.parametrize("argv", [["grade", "dev-1", "--prompt-version", "2"], ["check", "--prompt-version", "2"]])
def test_only_a_run_takes_a_prompt_version(argv: list[str], runs_dir: Path) -> None:
    with pytest.raises(SystemExit) as caught:
        cli.main(argv, model_factory=Factory())
    assert caught.value.code == 2 and not runs_dir.exists()


# ---- 모델을 부르기 전에 멈추는 경우


def test_key_and_price_are_checked_before_the_database(
    bench: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("POSTGRES_PORT", "1")  # DB에 닿기 전에 멈추므로 이 값은 쓰이지 않는다
    assert "claude-unknown-9의 가격이 가격표" in refused([*RUN, "--model", "claude-unknown-9"], capsys)
    monkeypatch.setenv("REQA_ANTHROPIC_API_KEY", " ")
    monkeypatch.setenv("ANTHROPIC_API_KEY", FAKE_OTHER_MODEL_KEY)  # 옛 이름으로 적어 둔 키로 넘어가 돌지 않는다
    said = refused(RUN, capsys)
    assert "REQA_ANTHROPIC_API_KEY가 없습니다" in said and FAKE_OTHER_MODEL_KEY not in said


def test_headers_from_the_environment_stop_the_run_before_the_database(
    bench: Path, runs_dir: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """SDK가 요청 머리에 더하는 환경 변수가 있으면 이 과제의 키 대신 그 값이 나갈 수 있다(model.require_key)."""
    monkeypatch.setenv("POSTGRES_PORT", "1")  # DB에 닿기 전에 멈추므로 이 값은 쓰이지 않는다
    monkeypatch.setenv("ANTHROPIC_CUSTOM_HEADERS", f"Authorization: Bearer {FAKE_OTHER_MODEL_KEY}")
    said = refused(RUN, capsys)
    assert "환경 변수 ANTHROPIC_CUSTOM_HEADERS가 있습니다" in said and FAKE_OTHER_MODEL_KEY not in said
    assert not runs_dir.exists()


def test_database_with_another_scope_is_refused(
    bench: Path, runs_dir: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(scope, "scope_mismatches", lambda conn: ["DB의 계약월이 다릅니다."])
    for argv in (RUN, ["grade", "dev-1"], ["check"]):
        assert "DB의 계약월이 다릅니다." in refused(argv, capsys)
    assert not runs_dir.exists()


def test_account_or_sort_rule_other_than_decided_is_refused(
    bench: Path, agent_env: AgentDb, runs_dir: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """ask와 같은 확인이다(tests/test_ask.py). 채점도 모델이 쓴 SQL을 돌리므로 같은 계정으로만 한다."""
    commands = (RUN, ["grade", "dev-1"], ["check"])
    role = sql.Identifier(agent_env.user)
    agent_env.owner.execute(sql.SQL("GRANT INSERT ON apt_trade TO {}").format(role))
    for argv in commands:
        assert "정한 것 밖의 권한이 있습니다" in refused(argv, capsys)
    agent_env.owner.execute(sql.SQL("REVOKE INSERT ON apt_trade FROM {}").format(role))
    monkeypatch.setattr(db, "EXPECTED_DB_LOCALE", ("c", "en_US.utf8"))
    for argv in commands:
        assert "글자 정렬 규칙이 builtin C.UTF-8입니다" in refused(argv, capsys)
    assert not runs_dir.exists()


def test_database_that_gives_other_answers_is_refused(bench: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(RUN, model_factory=Factory(Oracle({1: api_error(401)}))) == 1
    path = questions_path(bench, "dev")
    path.write_text(path.read_text(encoding="utf-8").replace("[[1234]]", "[[4321]]"), encoding="utf-8")
    capsys.readouterr()
    said = refused(["run", "dev-2", *RUN[2:]], capsys)
    assert "문항 파일과 DB가 다른 점이 1개입니다" in said and "A01: 정답 SQL의 결과가 파일의 정답과 다릅니다." in said
    assert "4321" not in said
    assert "A01: 정답 SQL의 결과가" in refused(["check"], capsys)


def test_check_covers_both_files_of_every_set(bench: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["check"], model_factory=Factory()) == 0
    said = capsys.readouterr().err
    assert "v0.2 세트: 10문항의 정답 SQL이 이 DB에서도 파일의 정답을 냅니다." in said
    assert "v0.3 세트: 12문항의 정답 SQL이 이 DB에서도 파일의 정답을 냅니다." in said
    assert said.count("가짜 답 시험을 지났습니다.") == 2
    for folder in (bench, bench.parent / "v0.2"):
        for split in ("dev", "test"):
            path = questions_path(folder, split)
            kept = path.read_text(encoding="utf-8")
            path.write_text(kept.replace("[[1234]]", "[[4321]]"), encoding="utf-8")
            assert "A01: 정답 SQL의 결과가" in refused(["check"], capsys)
            path.unlink()
            assert f"문항 파일이 없습니다: {path.as_posix()}" in refused(["check"], capsys)
            path.write_text(kept, encoding="utf-8")


def test_grader_that_fails_the_fake_answers_is_refused(
    bench: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli, "selfcheck", lambda questions, tool: ({"정답": 1}, ["정답, A01: 틀렸다고 채점했습니다."]))
    for argv in (RUN, ["check"]):
        said = refused(argv, capsys)
        assert "가짜 답 시험에서 어긋난 것이 1개입니다. 정답, A01: 틀렸다고 채점했습니다." in said


def test_run_with_other_conditions_is_refused(bench: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(RUN, model_factory=Factory()) == 0
    capsys.readouterr()
    assert "repeats: 처음 1, 지금 2" in refused([*RUN, "--repeats", "2"], capsys)


def test_test_set_with_uncommitted_changes_is_refused(
    bench: Path, runs_dir: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(conditions, "git_state", lambda: ("a" * 40, True))
    assert "커밋하지 않은 변경이 없는 저장소에서만" in refused(["run", "t", "--set", "test", "--max-usd", "9"], capsys)
    assert not (runs_dir / "t").exists()


@pytest.mark.parametrize(
    "argv",
    [
        ["run", "ask", "--set", "dev", "--max-usd", "3"],  # ask의 기록이 드는 폴더다
        ["run", "../밖", "--set", "dev", "--max-usd", "3"],
        ["run", "a/b", "--set", "dev", "--max-usd", "3"],
        ["run", "", "--set", "dev", "--max-usd", "3"],
        ["run", "dev-1", "--set", "dev"],  # 상한은 적어야 한다
        ["run", "dev-1", "--max-usd", "3"],
        ["run", "dev-1", "--set", "dev", "--max-usd", "0"],
        ["run", "dev-1", "--set", "dev", "--max-usd", "nan"],
        ["run", "dev-1", "--set", "dev", "--max-usd", "inf"],
        ["run", "dev-1", "--set", "dev", "--max-usd", "삼"],
        ["run", "dev-1", "--set", "dev", "--max-usd", "3", "--repeats", "0"],
        ["run", "dev-1", "--set", "dev", "--max-usd", "3", "--repeats", "1.5"],
        ["run", "dev-1", "--set", "all", "--max-usd", "3"],
        ["grade", "ask"],
        ["run", "lost", "--set", "dev", "--max-usd", "3"],  # 깨진 줄에 쓴 돈을 적어 두는 폴더다(CLAUDE.md)
        ["grade", "lost"],
        ["run", "con", "--set", "dev", "--max-usd", "3"],  # Windows의 장치 이름. 이 이름으로는 폴더가 생기지 않는다
        ["run", "nul.1", "--set", "dev", "--max-usd", "3"],  # 점 뒤에 무엇이 붙어도 장치 이름이다
        ["run", "com1", "--set", "dev", "--max-usd", "3"],
        ["run", "lpt9.dev", "--set", "dev", "--max-usd", "3"],
        ["grade", "aux"],
        ["run", "dev-1.", "--set", "dev", "--max-usd", "3"],  # Windows는 끝의 점을 떼어 dev-1과 같은 폴더로 만든다
        ["run", "..", "--set", "dev", "--max-usd", "3"],
        ["grade", "dev-1", "--without"],  # 뺄 문항을 하나는 적어야 한다
        ["compare", "dev-1"],  # 실행 둘을 적어야 한다
        ["compare", "ask", "dev-1"],
        [],
    ],
)
def test_malformed_commands_are_refused(argv: list[str], runs_dir: Path) -> None:
    with pytest.raises(SystemExit) as caught:
        cli.main(argv, model_factory=Factory())
    assert caught.value.code == 2 and not runs_dir.exists()


def test_questions_are_looked_for_in_the_repository_wherever_the_command_runs(
    bench: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """문항 폴더는 저장소 맨 위에서 구한다(paths.from_root). 명령을 돌린 폴더에서 찾으면 다른 폴더에서는 파일이 없다."""
    monkeypatch.setattr(cli, "questions_dir", questions_dir)  # 코드에 적힌 것은 상대 경로다
    monkeypatch.setattr(paths, "from_root", lambda path: tmp_path / path)  # tmp_path를 저장소 맨 위로 삼는다
    (tmp_path / "elsewhere").mkdir()
    monkeypatch.chdir(tmp_path / "elsewhere")
    assert cli.main(["check"]) == 0
    assert cli.main(RUN, model_factory=Factory()) == 0
    assert cli.main(["grade", "dev-1"]) == 0


@pytest.mark.parametrize("name", ["pilot", "dev-3", "v0.3_test", "v02-dev.1", "com10", "console", "asks", "lost-1"])
def test_ordinary_run_names_are_accepted(name: str) -> None:
    """막는 것은 정확히 그 이름일 때뿐이다. 장치 이름은 Python의 ntpath.isreserved로 본다(3.13)."""
    assert cli._run_name(name) == name


# ---- 채점을 못 하는 경우와 쓰지 않는 경우


def test_grading_needs_the_run_its_records_and_the_same_questions(
    bench: Path, runs_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert "조건 파일이 없습니다" in refused(["grade", "never-run"], capsys)
    assert cli.main(RUN, model_factory=Factory()) == 0
    records = runs_dir / "dev-1" / "records.jsonl"
    kept = records.read_bytes()
    records.write_bytes(b"")
    assert "채점할 기록이 없습니다" in refused(["grade", "dev-1"], capsys)
    records.write_bytes(kept[:-10])
    assert "6번째 줄을 읽지 못했습니다" in refused(["grade", "dev-1"], capsys)
    records.write_bytes(kept)
    path = questions_path(bench, "dev")
    path.write_text(path.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    assert "이 실행을 시작할 때의 파일과 다릅니다" in refused(["grade", "dev-1"], capsys)
    assert not (runs_dir / "dev-1" / "summary.md").exists()


def test_grading_uses_the_limits_of_the_run_and_checks_the_answers(
    bench: Path, runs_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """그 실행이 두 행까지 받았다면 세 행짜리 정답(D01)은 그 제한으로 나올 수 없으므로 채점을 시작하지 않는다."""
    assert cli.main(RUN, model_factory=Factory()) == 0
    path = runs_dir / "dev-1" / "conditions.json"
    written = json.loads(path.read_text(encoding="utf-8"))
    assert written["same"]["sql_limits"]["max_rows"] == 50
    written["same"]["sql_limits"]["max_rows"] = 2
    path.write_text(json.dumps(written), encoding="utf-8")
    capsys.readouterr()
    said = refused(["grade", "dev-1"], capsys)
    assert "문항 파일과 DB가 다른 점이 1개입니다" in said and "D01: SQL이 오류를 냈거나 결과가" in said
    assert not (runs_dir / "dev-1" / "grades.jsonl").exists()


def test_odd_answers_do_not_stop_the_grading(bench: Path, runs_dir: Path) -> None:
    """답 하나 때문에 grade가 죽으면 그 실행의 다른 답도 채점하지 못한다. 세 답 모두 표는 정답 그대로다."""
    changes = {  # 답을 내는 요청의 순번마다 바꿀 것
        2: {"sql": "SELECT factorial(2000)"},
        4: {"sql": "SELECT '\ud800'"},
        6: {"columns": ["단지명\ud800", "평균"]},
    }

    class Odd(Oracle):
        def invoke(self, messages: Sequence[Any], /) -> AIMessage:
            reply = super().invoke(messages)
            if self.requests in changes:
                (block,) = reply.content
                block["text"] = json.dumps(json.loads(block["text"]) | changes[self.requests])
            return reply

    assert cli.main(RUN, model_factory=Factory(Odd())) == 0
    assert cli.main(["grade", "dev-1"]) == 0
    lines = (runs_dir / "dev-1" / "grades.jsonl").read_text(encoding="utf-8").splitlines()
    grades = [json.loads(line) for line in lines]
    assert [line["correct"] for line in grades] == [True] * 6
    assert [line["grounding"] for line in grades] == ["mismatch", "mismatch", "rounded", "exact", None, None]
    assert grades[1]["answer"]["sql"] == "SELECT '\ud800'" and grades[2]["answer"]["columns"][0] == "단지명\ud800"


def test_grading_twice_gives_the_same_grades(bench: Path, runs_dir: Path) -> None:
    assert cli.main(RUN, model_factory=Factory()) == 0
    records = runs_dir / "dev-1" / "records.jsonl"
    before = records.read_bytes()
    assert cli.main(["grade", "dev-1"]) == 0
    first = (runs_dir / "dev-1" / "grades.jsonl").read_bytes()
    assert cli.main(["grade", "dev-1"]) == 0
    assert (runs_dir / "dev-1" / "grades.jsonl").read_bytes() == first
    assert records.read_bytes() == before  # 채점은 기록을 고치지 않는다


def test_causes_written_by_hand_are_read_wherever_the_results_go(
    bench: Path, runs_dir: Path, causes_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    class Wrong(Oracle):
        """둘째 요청(첫 문항의 답)에서 표의 값과 SQL을 모두 틀리게 낸다."""

        def invoke(self, messages: Sequence[Any], /) -> AIMessage:
            reply = super().invoke(messages)
            if self.requests == 2:
                (block,) = reply.content
                block["text"] = json.dumps(json.loads(block["text"]) | {"sql": "SELECT 5", "rows": [[5]]})
            return reply

    assert cli.main(RUN, model_factory=Factory(Wrong())) == 0
    assert cli.main(["grade", "dev-1"]) == 0
    summary = runs_dir / "dev-1" / "summary.md"
    assert "| 아직 붙이지 않음 | 1 |" in summary.read_text(encoding="utf-8")

    written = {"question_id": "A01", "repeat": 1, "cause": "해제 건 처리", "why": "가짜 까닭"}
    causes_dir.mkdir()
    (causes_dir / "dev-1_causes.jsonl").write_text(json.dumps(written, ensure_ascii=False), encoding="utf-8")
    assert cli.main(["grade", "dev-1"]) == 0
    text = summary.read_text(encoding="utf-8")
    assert "| 해제 건 처리 | 1 |" in text and "| 아직 붙이지 않음 | 0 |" in text
    first = (runs_dir / "dev-1" / "grades.jsonl").read_text(encoding="utf-8").splitlines()[0]
    assert json.loads(first)["cause"] == "해제 건 처리"

    capsys.readouterr()
    (causes_dir / "dev-1_causes.jsonl").write_text(json.dumps(written | {"repeat": 2}), encoding="utf-8")
    assert "dev-1_causes.jsonl의 1번째 줄이 맞지 않습니다" in refused(["grade", "dev-1"], capsys)
    assert summary.read_text(encoding="utf-8") == text  # 맞지 않으면 앞서 쓴 결과도 그대로 둔다


def test_out_writes_a_copy_for_the_repository(bench: Path, runs_dir: Path, tmp_path: Path) -> None:
    out = tmp_path / "results" / "v0.3"
    assert cli.main(RUN, model_factory=Factory()) == 0
    assert cli.main(["grade", "dev-1", "--out", str(out)]) == 0
    assert sorted(path.name for path in out.iterdir()) == ["dev-1_grades.jsonl", "dev-1_summary.md"]
    for name in ("grades.jsonl", "summary.md"):
        assert (out / f"dev-1_{name}").read_bytes() == (runs_dir / "dev-1" / name).read_bytes()


@pytest.mark.parametrize("leak", [FAKE_MODEL_KEY, FAKE_KEY, "sk-" + "ant-" + "x" * 8])
def test_results_with_a_key_in_them_are_not_written(
    bench: Path, runs_dir: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, leak: str
) -> None:
    monkeypatch.setenv("DATA_GO_KR_SERVICE_KEY", FAKE_KEY)
    assert cli.main(RUN, model_factory=Factory()) == 0
    records = runs_dir / "dev-1" / "records.jsonl"
    records.write_text(
        records.read_text(encoding="utf-8").replace("SELECT 1234", f"SELECT '{leak}', 1234"), encoding="utf-8"
    )
    said = refused(["grade", "dev-1", "--out", str(runs_dir / "out")], capsys)
    assert "인증키나 그 모양의 글이 들어 있습니다" in said and leak not in said
    assert not (runs_dir / "dev-1" / "grades.jsonl").exists() and not (runs_dir / "out").exists()


@pytest.mark.parametrize("leak", [FAKE_MODEL_KEY, FAKE_KEY, "sk-" + "ant-" + "x" * 8])
def test_summary_with_a_key_in_it_is_not_written(
    bench: Path, runs_dir: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, leak: str
) -> None:
    """채점 결과(grades.jsonl)에는 없고 요약에만 드는 글도 본다. 실행 전체를 멈춘 까닭이 그런 글이다."""
    monkeypatch.setenv("DATA_GO_KR_SERVICE_KEY", FAKE_KEY)
    folder = runs_dir / "dev-1"
    assert cli.main(RUN, model_factory=Factory(Oracle({1: api_error(401)}))) == 1
    assert cli.main(["grade", "dev-1"]) == 0
    assert (folder / "grades.jsonl").read_bytes() == b""  # 시도로 센 것이 없어 채점 결과는 비어 있다
    before = (folder / "summary.md").read_text(encoding="utf-8")
    assert "모델 키가 맞지 않습니다(401)" in before
    (record,) = read_records(folder / "records.jsonl")
    record["halt"]["why"] += f" {leak}"
    (folder / "records.jsonl").write_text(json.dumps(record, ensure_ascii=False) + "\n", encoding="utf-8")
    capsys.readouterr()
    said = refused(["grade", "dev-1", "--out", str(runs_dir / "out")], capsys)
    assert "인증키나 그 모양의 글이 들어 있습니다" in said and leak not in said
    assert (folder / "summary.md").read_text(encoding="utf-8") == before and not (runs_dir / "out").exists()


# ---- 일부 문항을 뺀 숫자와 두 실행 견주기


def test_grade_can_show_the_numbers_without_some_questions(
    bench: Path, runs_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(RUN, model_factory=Factory()) == 0
    assert cli.main(["grade", "dev-1"]) == 0
    folder = runs_dir / "dev-1"
    plain = (folder / "grades.jsonl").read_bytes()
    assert cli.main(["grade", "dev-1", "--without", "A02", "F08"]) == 0
    summary = (folder / "summary.md").read_text(encoding="utf-8")
    assert "- 만든 명령: `python -m real_estate_qa_agent.evaluate grade dev-1 --without A02 F08`\n" in summary
    assert "| **전체** | 6 | 6 | 100.0% | 0 |" in summary.split("## 일부 문항을 뺀 숫자")[0]
    assert "| **전체** | 4 | 4 | 100.0% | 0 |" in summary.split("## 일부 문항을 뺀 숫자")[1].split("## ")[0]
    assert (folder / "grades.jsonl").read_bytes() == plain  # 실행마다의 줄은 그대로다
    capsys.readouterr()
    assert "--without에 적은 문항이 이 실행에 없습니다: Z99." in refused(["grade", "dev-1", "--without", "Z99"], capsys)
    assert (folder / "summary.md").read_text(encoding="utf-8") == summary  # 맞지 않으면 앞서 쓴 요약도 그대로 둔다


class WrongFirst(Oracle):
    """둘째 요청(첫 문항의 답)에서 표의 값과 SQL을 모두 틀리게 낸다."""

    def invoke(self, messages: Sequence[Any], /) -> AIMessage:
        reply = super().invoke(messages)
        if self.requests == 2:
            (block,) = reply.content
            block["text"] = json.dumps(json.loads(block["text"]) | {"sql": "SELECT 5", "rows": [[5]]})
        return reply


def test_compare_two_finished_runs(
    bench: Path, runs_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(RUN, model_factory=Factory(WrongFirst())) == 0
    assert cli.main(["run", "dev-2", *RUN[2:]], model_factory=Factory()) == 0
    before = {name: (runs_dir / name / "records.jsonl").read_bytes() for name in ("dev-1", "dev-2")}
    capsys.readouterr()
    out, factory = tmp_path / "results" / "v0.3", Factory()
    assert cli.main(["compare", "dev-1", "dev-2", "--out", str(out)], model_factory=factory) == 0
    assert factory.calls == []  # 견주는 일은 모델을 만들지 않는다
    text = (runs_dir / "dev-2" / "compare_dev-1.md").read_text(encoding="utf-8")
    assert [path.name for path in out.iterdir()] == ["dev-2_compare_dev-1.md"]
    assert (out / "dev-2_compare_dev-1.md").read_text(encoding="utf-8") == text
    assert text.startswith("# 두 실행 견주기: dev-1(기준 실행)과 dev-2(새 실행)\n")
    assert f"- 채점한 커밋: {'b' * 40}\n" in text
    assert "| 새 실행에서 더 많이 맞은 문항 | 1 |" in text and "| 맞은 횟수가 같은 문항 | 5 |" in text
    assert "| A01 | 0 | 1 |" in text
    assert "판정하지 않습니다." in text and "두 실행의 프롬프트가 같습니다." in text  # dev이고 프롬프트도 같다
    printed = capsys.readouterr()
    assert "두 실행을 견준 글을 썼습니다" in printed.err
    for secret in ("질문 글", "가온타운", "SELECT"):
        assert secret not in printed.out + printed.err + text
    # 견주는 일은 기록을 고치지 않고 채점 결과도 쓰지 않는다.
    assert {name: (runs_dir / name / "records.jsonl").read_bytes() for name in before} == before
    assert sorted(path.name for path in (runs_dir / "dev-2").iterdir()) == [
        "compare_dev-1.md",
        "conditions.json",
        "records.jsonl",
    ]


def test_compare_refuses_runs_that_cannot_be_paired(
    bench: Path, runs_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(RUN, model_factory=Factory()) == 0
    capsys.readouterr()
    assert "같은 실행을 두 번 적었습니다" in refused(["compare", "dev-1", "dev-1"], capsys)
    assert "조건 파일이 없습니다" in refused(["compare", "dev-1", "never-run"], capsys)
    half = ["run", "half", *RUN[2:]]
    assert cli.main(half, model_factory=Factory(Oracle({4: api_error(401)}))) == 1  # 둘째 문항에서 멈춘다
    capsys.readouterr()
    for argv in (["compare", "dev-1", "half"], ["compare", "half", "dev-1"]):
        assert "half은(는) 아직 5번이 남은 실행입니다. 두 실행을 모두 끝낸 뒤에 견줍니다." in refused(argv, capsys)
    assert cli.main(["run", "twice", *RUN[2:], "--repeats", "2"], model_factory=Factory()) == 0
    capsys.readouterr()
    assert "두 실행의 회차 수이(가) 달라 문항끼리 견줄 수 없습니다." in refused(["compare", "dev-1", "twice"], capsys)
    assert not list(runs_dir.glob("*/compare_*.md"))


@pytest.mark.parametrize("leak", [FAKE_MODEL_KEY, FAKE_KEY, "sk-" + "ant-" + "x" * 8])
def test_comparison_with_a_key_in_it_is_not_written(
    bench: Path, runs_dir: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, leak: str
) -> None:
    monkeypatch.setenv("DATA_GO_KR_SERVICE_KEY", FAKE_KEY)
    assert cli.main(RUN, model_factory=Factory()) == 0
    assert cli.main(["run", "dev-2", *RUN[2:]], model_factory=Factory()) == 0
    # 견준 글에 기록에서 그대로 옮겨지는 글은 커밋의 이름뿐이다. 거기에 키가 섞인 경우를 지어낸다.
    records = runs_dir / "dev-2" / "records.jsonl"
    text = records.read_text(encoding="utf-8")
    assert f'"commit": "{"a" * 40}"' in text
    records.write_text(text.replace(f'"commit": "{"a" * 40}"', f'"commit": "{leak}"'), encoding="utf-8")
    said = refused(["compare", "dev-1", "dev-2", "--out", str(runs_dir / "out")], capsys)
    assert "인증키나 그 모양의 글이 들어 있습니다" in said and leak not in said
    assert not list(runs_dir.glob("*/compare_*.md")) and not (runs_dir / "out").exists()


# ---- DB가 없을 때


def test_unreachable_database_is_reported(
    bench: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("POSTGRES_PORT", "1")
    assert "DB에 연결하지 못했거나 연결이 끊겼습니다" in refused(RUN, capsys)


def test_database_lost_in_the_middle_stops_the_run(
    bench: Path, agent_env: AgentDb, runs_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    class Cutting(Oracle):
        """셋째 요청(둘째 문항의 첫 요청)을 받으면 서버 쪽에서 이 계정의 연결을 끊는다."""

        def invoke(self, messages: Sequence[Any], /) -> AIMessage:
            reply = super().invoke(messages)
            if self.requests == 3:
                agent_env.owner.execute(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE usename = %s", (agent_env.user,)
                )
            return reply

    assert cli.main(RUN, model_factory=Factory(Cutting())) == 1
    assert "멈췄습니다: DB 연결이 끊겼습니다" in capsys.readouterr().err
    records = read_records(runs_dir / "dev-1" / "records.jsonl")
    assert [(r["question_id"], r["outcome"], r["cost_usd"]) for r in records] == [
        ("A01", "answer", 0.02),
        ("A02", None, 0.01),
    ]
    assert cli.main(RUN, model_factory=Factory()) == 0  # 다시 돌리면 끊긴 문항부터 잇는다
