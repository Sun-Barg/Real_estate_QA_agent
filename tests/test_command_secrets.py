"""ask 밖의 명령도 화면의 로그에서 키와 비밀번호를 가리는지 본다.

오류 글에 비밀 값이 섞여 나오는 경우를 지어낸다. ask의 같은 시험은 tests/test_ask.py에 있다
(test_keys_and_passwords_are_masked_in_log_lines). 2026-12-25의 전체 검수가 짚은 것이다. evaluate, questions, role에서
로그 가리개에 비밀 값을 넘기지 않게 고쳐도 테스트가 모두 지났다. ingest, report, search_eval은 v0.4에서 더했다.

비밀 값이 어떤 모양으로 적혀도 가리는지와 traceback을 가리는지는 tests/test_logs.py가 본다.
"""

from __future__ import annotations

from types import ModuleType

import psycopg
import pytest
from conftest import AgentDb
from fakes import FAKE_KEY, FAKE_LAW_KEY, FAKE_MODEL_KEY

from real_estate_qa_agent import ingest, report, role
from real_estate_qa_agent.config import load_settings
from real_estate_qa_agent.errors import AgentSetupError
from real_estate_qa_agent.evaluate import __main__ as evaluate_cli
from real_estate_qa_agent.law import __main__ as law_cli
from real_estate_qa_agent.questions import __main__ as questions_cli
from real_estate_qa_agent.search_eval import __main__ as search_eval_cli

# 명령마다 비밀 값이 든 오류를 낼 자리. 에이전트 계정을 쓰는 명령은 DB에 붙은 뒤 그 계정의 권한을 확인하고
# (check_agent_role), 적재 계정을 쓰는 명령은 저마다 제 일을 하는 함수를 부른다.
COMMANDS: dict[str, tuple[ModuleType, str, list[str]]] = {
    "evaluate check": (evaluate_cli, "check_agent_role", ["check"]),
    "evaluate run": (evaluate_cli, "check_agent_role", ["run", "dev-1", "--set", "dev", "--max-usd", "5"]),
    "evaluate grade": (evaluate_cli, "check_agent_role", ["grade", "dev-1"]),
    "questions check": (questions_cli, "check_agent_role", ["check"]),
    "role --check": (role, "check_agent_role", ["--check"]),
    "ingest fetch": (ingest, "run_fetch", ["fetch"]),
    "ingest load": (ingest, "run_load", ["load"]),
    "law fetch": (law_cli, "run_fetch", ["fetch"]),
    "law load": (law_cli, "read_saved", ["load"]),
    "law report": (law_cli, "read_laws", ["report", "--out", "never_written.md"]),
    "report": (report, "build_report", ["--out", "never_written.md"]),
    "search_eval check": (search_eval_cli, "load_questions", ["check", "dev"]),
    "search_eval grade": (search_eval_cli, "read_run", ["grade", "dev"]),
}
LEAK = "키 {}, 인증키 {}, {}, 비밀번호 {}, {}"
MASKED = LEAK.format("***", "***", "***", "***", "***")


@pytest.fixture
def secrets(agent_env: AgentDb, monkeypatch: pytest.MonkeyPatch) -> tuple[str, ...]:
    """명령이 설정에서 읽는 비밀 값 다섯: 모델 키, 공공데이터포털과 법제처의 인증키, 에이전트 계정과 적재 계정의 비밀번호."""
    monkeypatch.setenv("DATA_GO_KR_SERVICE_KEY", FAKE_KEY)
    monkeypatch.setenv("LAW_GO_KR_OC", FAKE_LAW_KEY)
    loader_password = load_settings().db.password
    assert loader_password
    return FAKE_MODEL_KEY, FAKE_KEY, FAKE_LAW_KEY, agent_env.password, loader_password


@pytest.mark.parametrize("command", COMMANDS)
def test_keys_and_passwords_are_masked_in_log_lines(
    command: str, secrets: tuple[str, ...], monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    module, place, argv = COMMANDS[command]

    def leak(*args: object, **kwargs: object) -> None:
        raise AgentSetupError(LEAK.format(*secrets))

    monkeypatch.setattr(module, place, leak)
    assert module.main(argv) == 1
    printed = capsys.readouterr()
    assert MASKED in printed.err
    assert not any(secret in printed.out + printed.err for secret in secrets)


def test_role_masks_the_error_text_of_the_database(
    secrets: tuple[str, ...], monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    """DB가 낸 오류 글은 로그 가리개와 따로 한 번 더 가린다(role.py). 접속 오류의 글에는 접속 정보가 섞일 수 있다."""

    def broken(owner: object, name: str, password: str | None) -> bool:
        raise psycopg.OperationalError(LEAK.format(*secrets) + "\n")

    monkeypatch.setattr(role, "ensure_agent_role", broken)
    assert role.main([]) == 1
    printed = capsys.readouterr()
    assert f"DB 오류: {MASKED}" in printed.err
    assert not any(secret in printed.out + printed.err for secret in secrets)
