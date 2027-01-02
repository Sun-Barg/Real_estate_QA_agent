"""명령줄(ask) 시험: 부르기 전의 확인, 화면에 보이는 것, 끝 코드.

모델 자리에는 가짜 모델을 끼운다(main의 model_factory). DB와 SQL 도구는 실제 것이고, conftest의 agent_env가
임시 스키마와 임시 읽기 계정으로 접속하게 환경 변수를 맞춘다. 화면에 보일 글을 만드는 render_run은 DB 없이 본다.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import anthropic
import psycopg
import pytest
from conftest import AgentDb
from fake_model import (
    FakeClaudeApi,
    FakeSqlTool,
    ScriptedModel,
    ai_answer,
    ai_empty,
    ai_sql,
    answer_json,
    api_message,
    api_text,
    api_thinking,
    api_tool_use,
)
from fakes import FAKE_MODEL_KEY, FAKE_OTHER_MODEL_KEY, items_for, unit_with
from psycopg import sql

from real_estate_qa_agent import ask, db, graph, scope
from real_estate_qa_agent.ask import MAX_QUESTION_CHARS, render_run
from real_estate_qa_agent.cache import UnitKey
from real_estate_qa_agent.config import load_settings
from real_estate_qa_agent.errors import AgentSetupError
from real_estate_qa_agent.graph import Agent
from real_estate_qa_agent.model import DEFAULT_MODEL, build_model
from real_estate_qa_agent.prompt import load_prompt
from real_estate_qa_agent.records import TOTAL_LIMIT_USD, TOTAL_NAME, append_record, read_records
from real_estate_qa_agent.sqltool import SqlLimits, SqlResult, SqlTool

QUESTION = "2024년 7월 종로구 거래는 몇 건인가요?"
COUNT_SQL = 'SELECT count(*) AS "거래 건수" FROM apt_trade_not_cancelled'
ANSWER_TEXT = "해제된 거래를 뺀 거래는 2건입니다."
UNIT = UnitKey("11110", "202407")


class Factory:
    """build_model 자리에 끼운다. 받은 인자를 남기고, 정해 둔 응답을 내는 가짜 모델을 돌려준다."""

    def __init__(self, replies: list) -> None:
        self.model = ScriptedModel(replies)
        self.calls: list[tuple[str | None, dict[str, Any]]] = []

    def __call__(self, api_key: str | None, **kwargs: Any) -> ScriptedModel:
        self.calls.append((api_key, kwargs))
        return self.model


def answering() -> Factory:
    return Factory([ai_sql(COUNT_SQL), ai_answer(sql=COUNT_SQL, rows=[[2]], answer_text=ANSWER_TEXT)])


@pytest.fixture
def loaded_env(agent_env: AgentDb) -> AgentDb:
    """거래 세 건(하나는 해제된 것)이 든 임시 스키마와, 그리로 접속하게 맞춘 환경 변수."""
    items = items_for(UNIT, 3)
    items[0]["cdealType"] = "O"
    items[0]["cdealDay"] = "24.08.01"
    db.replace_unit(agent_env.owner, *unit_with(UNIT, items))
    return agent_env


# ---- 답이 나올 때


def test_answer_is_printed_with_its_table_sql_and_notice(loaded_env: AgentDb, capsys) -> None:
    factory = answering()
    assert ask.main([QUESTION], model_factory=factory) == 0
    out = capsys.readouterr().out
    assert out.startswith(f"[답함] {ANSWER_TEXT}\n")
    assert "| 거래 건수 |\n| --- |\n| 2 |\n" in out
    assert f"답 표를 만든 SQL:\n{COUNT_SQL}\n" in out
    # 출처, 범위, 안내는 모델이 아니라 코드가 붙인다(가짜 모델의 답에는 이 글이 없다).
    for phrase in (
        scope.DATA_SOURCE,
        f"{scope.REGION_LABEL}, 계약월 {scope.FIRST_MONTH} ~ {scope.LAST_MONTH}",
        f"{scope.FETCHED_ON}에 받은 것까지",
        "관계없는 개인 과제",
        "틀릴 수 있습니다",
        "원문 자료를 직접 확인하세요",
        "법률·세무 자문이나 투자 권유가 아닙니다",
    ):
        assert phrase in out
    # SQL은 임시 스키마에서 실제로 돌았다: 모델이 둘째 요청에서 받은 도구 결과가 두 건이다.
    assert '"rows": [[2]]' in factory.model.calls[1][-1].content


def test_trace_adds_the_sql_and_what_was_spent(loaded_env: AgentDb, capsys) -> None:
    assert ask.main(["--trace", QUESTION], model_factory=answering()) == 0
    out = capsys.readouterr().out
    assert out.startswith("-- SQL 1 (")
    assert f"초, 1행)\n{COUNT_SQL}\n" in out
    assert f"-- 모델 fake-model-for-tests, 프롬프트 판 {load_prompt().version}, 요청 2번, SQL 1번, " in out
    # 200×4 + 40×20 = 1,600 (100만분의 1달러)
    assert "-- 토큰: 입력 200, 캐시에 씀 0, 캐시에서 읽음 0, 출력 40. 비용 0.0016달러" in out


def test_model_factory_gets_the_key_the_limits_and_the_model_name(loaded_env: AgentDb) -> None:
    default, other = answering(), answering()
    ask.main([QUESTION], model_factory=default)
    ask.main(["--model", "claude-haiku-5-5", QUESTION], model_factory=other)
    assert default.calls == [(FAKE_MODEL_KEY, {"limits": SqlLimits(), "model": DEFAULT_MODEL})]
    assert other.calls == [(FAKE_MODEL_KEY, {"limits": SqlLimits(), "model": "claude-haiku-5-5"})]


def test_build_model_is_used_when_no_factory_is_given(loaded_env: AgentDb, monkeypatch: pytest.MonkeyPatch) -> None:
    factory = answering()
    monkeypatch.setattr(ask, "build_model", factory)
    assert ask.main([QUESTION]) == 0
    assert len(factory.calls) == 1


@pytest.mark.parametrize("sdk_level", [logging.NOTSET, logging.DEBUG])  # ANTHROPIC_LOG=debug면 SDK가 DEBUG로 맞춘다
def test_whole_command_with_the_real_client_and_a_fake_api(
    loaded_env: AgentDb, runs_dir: Path, capsys, sdk_level: int
) -> None:
    logging.getLogger("anthropic").setLevel(sdk_level)
    api = FakeClaudeApi(
        [
            api_message([api_thinking("sig-1"), api_tool_use(COUNT_SQL)], "tool_use"),
            api_message(
                [api_thinking("sig-2"), api_text(answer_json(sql=COUNT_SQL, rows=[[2]], answer_text=ANSWER_TEXT))],
                "end_turn",
            ),
        ]
    )
    client = anthropic.DefaultHttpxClient(transport=api.transport())

    def factory(api_key: str | None, **kwargs: Any):
        return build_model(api_key, http_client=client, **kwargs)

    assert ask.main([QUESTION], model_factory=factory) == 0
    printed = capsys.readouterr()
    assert printed.out.startswith(f"[답함] {ANSWER_TEXT}\n")
    assert "HTTP Request" not in printed.err  # SDK가 쓰는 HTTP 라이브러리의 요청 로그는 화면에 찍지 않는다
    assert QUESTION not in printed.err  # SDK의 요청 본문 로그도 찍지 않는다
    assert [str(request.url) for request in api.requests] == ["https://api.anthropic.com/v1/messages"] * 2
    assert api.bodies[0]["model"] == DEFAULT_MODEL
    assert api.bodies[0]["messages"] == [{"role": "user", "content": QUESTION}]
    assert '"rows": [[2]]' in api.bodies[1]["messages"][2]["content"][0]["content"]
    (record,) = read_records(runs_dir / "ask" / "records.jsonl")
    assert [call["message_id"] for call in record["calls"]] == ["msg_fake_01"] * 2


def test_question_is_trimmed_and_may_be_as_long_as_the_cap(loaded_env: AgentDb) -> None:
    factory = answering()
    longest = "가" * MAX_QUESTION_CHARS
    assert ask.main([f"  {longest}\n"], model_factory=factory) == 0
    assert factory.model.calls[0][1].content == longest


# ---- 기록과 비용


def test_every_question_leaves_a_record(loaded_env: AgentDb, runs_dir: Path) -> None:
    ask.main([QUESTION], model_factory=answering())
    ask.main([QUESTION], model_factory=Factory([ai_empty("refusal")]))
    first, second = read_records(runs_dir / "ask" / "records.jsonl")
    assert (first["question"], first["outcome"], first["cost_usd"]) == (QUESTION, "answer", 0.0016)
    assert (first["sql"][0]["query"], first["sql"][0]["rows"]) == (COUNT_SQL, [[2]])
    assert first["answer"]["answer_text"] == ANSWER_TEXT and first["prompt_version"] == load_prompt().version
    assert first["elapsed_s"] > 0
    assert (second["outcome"], second["cost_usd"]) == ("refusal", 0.0008)


def test_money_spent_before_the_run_broke_off_is_recorded(
    loaded_env: AgentDb, runs_dir: Path, capsys, monkeypatch
) -> None:
    def cut(self: SqlTool, query: str) -> SqlResult:
        raise psycopg.OperationalError("가짜 연결 끊김")

    monkeypatch.setattr(SqlTool, "run", cut)
    assert ask.main([QUESTION], model_factory=answering()) == 1
    assert "가짜 연결 끊김" in capsys.readouterr().err
    (record,) = read_records(runs_dir / "ask" / "records.jsonl")
    assert (record["outcome"], record["cost_usd"], len(record["calls"])) == (None, 0.0008, 1)


def test_key_is_masked_in_the_record(loaded_env: AgentDb, runs_dir: Path) -> None:
    ask.main([QUESTION], model_factory=Factory([ai_answer(answer_text=f"키는 {FAKE_MODEL_KEY}입니다.")]))
    assert FAKE_MODEL_KEY not in (runs_dir / "ask" / "records.jsonl").read_text(encoding="utf-8")


def test_answer_from_another_model_is_a_warning(loaded_env: AgentDb, capsys) -> None:
    assert ask.main([QUESTION], model_factory=answering()) == 0
    warned = f"요청한 모델은 {DEFAULT_MODEL}인데 fake-model-for-tests이(가) 답했습니다."
    assert warned in capsys.readouterr().err


# ---- 답이 아닌 채 끝날 때


def test_run_without_an_answer_says_why_and_exits_with_1(loaded_env: AgentDb, capsys) -> None:
    refusal = ai_empty("refusal", stop_details={"type": "refusal", "category": "cyber"})
    assert ask.main([QUESTION], model_factory=Factory([refusal])) == 1
    out = capsys.readouterr().out
    assert out == "[모델의 거절] 답을 내지 못했습니다. 모델이 답하기를 거절했습니다(분류: cyber).\n"


def test_model_key_is_masked_if_it_ever_reaches_the_screen(loaded_env: AgentDb, capsys) -> None:
    leaking = Factory([ai_answer(answer_text=f"키는 {FAKE_MODEL_KEY}입니다.")])
    assert ask.main([QUESTION], model_factory=leaking) == 0
    printed = capsys.readouterr()
    assert "키는 ***입니다." in printed.out
    assert FAKE_MODEL_KEY not in printed.out + printed.err


def test_keys_and_passwords_are_masked_in_log_lines(agent_env: AgentDb, capsys, monkeypatch) -> None:
    """오류 글에 키나 비밀번호가 섞여 나오는 경우를 지어낸다. 로그 줄에서는 모두 가려져야 한다."""
    loader_password = load_settings().db.password

    def leak(conn: object) -> None:
        raise AgentSetupError(f"키 {FAKE_MODEL_KEY}, 비밀번호 {agent_env.password}, {loader_password}")

    monkeypatch.setattr(ask, "check_agent_role", leak)
    assert ask.main([QUESTION], model_factory=answering()) == 1
    err = capsys.readouterr().err
    assert "키 ***, 비밀번호 ***, ***" in err
    for secret in (FAKE_MODEL_KEY, agent_env.password, loader_password):
        assert secret not in err


def test_step_limit_overrun_is_reported_as_a_bug(loaded_env: AgentDb, capsys, monkeypatch) -> None:
    monkeypatch.setattr(graph, "recursion_limit", lambda max_calls: 2)
    assert ask.main([QUESTION], model_factory=answering()) == 1
    printed = capsys.readouterr()
    assert printed.out == ""
    assert "그래프가 정한 단계 수를 넘었습니다" in printed.err


# ---- 모델을 부르기 전에 멈추는 경우


def refused(argv: list[str], capsys) -> str:
    """main이 모델을 만들기 전에 1로 끝나는지 보고, 화면(stderr)에 찍힌 글을 돌려준다."""
    factory = answering()
    assert ask.main(argv, model_factory=factory) == 1
    printed = capsys.readouterr()
    assert factory.calls == [] and printed.out == ""
    return printed.err


def test_missing_model_key_stops_before_the_database(agent_env: AgentDb, capsys, monkeypatch) -> None:
    monkeypatch.setenv("REQA_ANTHROPIC_API_KEY", " ")
    monkeypatch.setenv("ANTHROPIC_API_KEY", FAKE_OTHER_MODEL_KEY)  # 옛 이름으로 적어 둔 키로 넘어가 돌지 않는다
    monkeypatch.setenv("POSTGRES_PORT", "1")  # DB에 닿기 전에 멈추므로 이 값은 쓰이지 않는다
    said = refused([QUESTION], capsys)
    assert "REQA_ANTHROPIC_API_KEY가 없습니다" in said and FAKE_OTHER_MODEL_KEY not in said


def test_headers_from_the_environment_stop_before_the_database(agent_env: AgentDb, capsys, monkeypatch) -> None:
    """SDK가 요청 머리에 더하는 환경 변수가 있으면 이 과제의 키 대신 그 값이 나갈 수 있다(model.require_key)."""
    monkeypatch.setenv("ANTHROPIC_CUSTOM_HEADERS", f"Authorization: Bearer {FAKE_OTHER_MODEL_KEY}")
    monkeypatch.setenv("POSTGRES_PORT", "1")  # DB에 닿기 전에 멈추므로 이 값은 쓰이지 않는다
    said = refused([QUESTION], capsys)
    assert "환경 변수 ANTHROPIC_CUSTOM_HEADERS가 있습니다" in said and FAKE_OTHER_MODEL_KEY not in said


def test_model_without_a_price_is_refused(agent_env: AgentDb, capsys) -> None:
    assert "claude-unknown-9의 가격이 가격표" in refused(["--model", "claude-unknown-9", QUESTION], capsys)


def test_spent_limit_of_the_version_is_refused(agent_env: AgentDb, runs_dir: Path, capsys) -> None:
    """평가 실행에 쓴 돈까지 더한다."""
    append_record(runs_dir / "test" / "records.jsonl", {"cost_usd": float(TOTAL_LIMIT_USD) - 2})
    append_record(runs_dir / "ask" / "records.jsonl", {"cost_usd": 1.5})
    said = refused([QUESTION], capsys)
    spent = f"{float(TOTAL_LIMIT_USD) - 0.5:.2f}"
    assert f"{TOTAL_NAME}의 상한 {TOTAL_LIMIT_USD}달러까지 1달러가 남지 않았습니다(쓴 돈 {spent}달러)." in said
    assert len(read_records(runs_dir / "ask" / "records.jsonl")) == 1  # 부르지 않았으면 기록도 없다


@pytest.mark.parametrize(
    ("question", "message"),
    [("   ", "질문이 비어 있습니다"), ("가" * (MAX_QUESTION_CHARS + 1), f"{MAX_QUESTION_CHARS + 1}자입니다")],
)
def test_empty_or_too_long_question_is_refused(agent_env: AgentDb, capsys, question: str, message: str) -> None:
    assert message in refused([question], capsys)


def test_database_with_another_sort_rule_is_refused(agent_env: AgentDb, capsys, monkeypatch) -> None:
    monkeypatch.setattr(db, "EXPECTED_DB_LOCALE", ("c", "en_US.utf8"))  # 지금 DB가 정한 것과 다른 것으로 보이게 한다
    err = refused([QUESTION], capsys)
    assert "글자 정렬 규칙이 builtin C.UTF-8입니다" in err and "docker compose down -v" in err


def test_account_with_more_than_select_is_refused(agent_env: AgentDb, capsys) -> None:
    agent_env.owner.execute(sql.SQL("GRANT INSERT ON apt_trade TO {}").format(sql.Identifier(agent_env.user)))
    assert "정한 것 밖의 권한이 있습니다" in refused([QUESTION], capsys)


def test_loader_account_is_refused_as_the_agent_account(agent_env: AgentDb, capsys, monkeypatch) -> None:
    loader = load_settings().db
    monkeypatch.setenv("REQA_AGENT_USER", loader.user)
    monkeypatch.setenv("REQA_AGENT_PASSWORD", loader.password)
    err = refused([QUESTION], capsys)
    assert "관리 권한을 갖고 있습니다" in err
    assert loader.password not in err


def test_missing_agent_password_is_reported_by_its_name(agent_env: AgentDb, capsys, monkeypatch) -> None:
    monkeypatch.setenv("REQA_AGENT_PASSWORD", "")
    assert "REQA_AGENT_PASSWORD가 없습니다" in refused([QUESTION], capsys)


def test_wrong_agent_password_is_reported_without_the_password(agent_env: AgentDb, capsys, monkeypatch) -> None:
    monkeypatch.setenv("REQA_AGENT_PASSWORD", "wrong-password-for-this-test")
    err = refused([QUESTION], capsys)
    assert "DB에 연결하지 못했습니다" in err and "real_estate_qa_agent.role" in err
    assert "wrong-password-for-this-test" not in err and agent_env.password not in err


def test_unreachable_database_is_reported(agent_env: AgentDb, capsys, monkeypatch) -> None:
    monkeypatch.setenv("POSTGRES_PORT", "1")
    assert "DB에 연결하지 못했습니다" in refused([QUESTION], capsys)


# ---- DB에 든 범위가 안내와 다를 때


def test_scope_difference_is_a_warning_and_the_run_goes_on(loaded_env: AgentDb, capsys) -> None:
    assert ask.main([QUESTION], model_factory=answering()) == 0
    err = capsys.readouterr().err
    assert "DB의 범위가 답 끝의 안내와 다릅니다" in err
    assert "DB의 계약월은 2024-07 ~ 2024-07" in err and "거래가 있는 구는 1개" in err


def test_empty_database_is_a_warning_too(agent_env: AgentDb, capsys) -> None:
    assert ask.main([QUESTION], model_factory=Factory([ai_answer()])) == 0
    assert "DB에 거래가 한 건도 없습니다" in capsys.readouterr().err


# ---- 화면에 보일 글(DB 없이)


def test_trace_shows_failed_and_truncated_sql() -> None:
    results = [
        SqlResult(query="SELECT nope", error='column "nope" does not exist', sqlstate="42703", elapsed_s=0.01),
        SqlResult(query=COUNT_SQL, columns=("거래 건수",), rows=((2,),), truncated=True, elapsed_s=0.123),
    ]
    model = ScriptedModel([ai_sql("SELECT nope"), ai_sql(COUNT_SQL), ai_answer(sql=COUNT_SQL, rows=[[2]])])
    run = Agent(model, FakeSqlTool(results=results)).ask(QUESTION)
    lines = render_run(run, trace=True).splitlines()
    assert lines[:5] == [
        '-- SQL 1 (0.01초, 오류: column "nope" does not exist)',
        "SELECT nope",
        "",
        "-- SQL 2 (0.12초, 1행(잘림))",
        COUNT_SQL,
    ]
    assert "SQL 1" not in render_run(run)  # --trace 없이는 실행한 SQL을 보이지 않는다
