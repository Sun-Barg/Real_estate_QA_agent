"""ask 밖의 명령도 화면의 로그에서 키와 비밀번호를 가리는지 본다.

오류 글에 비밀 값이 섞여 나오는 경우를 지어낸다. ask의 같은 시험은 tests/test_ask.py에 있다
(test_keys_and_passwords_are_masked_in_log_lines). 2026-12-25의 전체 검수가 짚은 것이다. evaluate, questions, role에서
로그 가리개에 비밀 값을 넘기지 않게 고쳐도 테스트가 모두 지났다.
"""

from __future__ import annotations

from types import ModuleType

import psycopg
import pytest
from conftest import AgentDb
from fakes import FAKE_KEY, FAKE_MODEL_KEY

from real_estate_qa_agent import role
from real_estate_qa_agent.config import load_settings
from real_estate_qa_agent.errors import AgentSetupError
from real_estate_qa_agent.evaluate import __main__ as evaluate_cli
from real_estate_qa_agent.questions import __main__ as questions_cli

# 명령마다 DB에 붙은 뒤 계정의 권한을 확인한다(check_agent_role). 그 자리에서 비밀 값이 든 오류를 낸다.
COMMANDS: dict[str, tuple[ModuleType, list[str]]] = {
    "evaluate check": (evaluate_cli, ["check"]),
    "evaluate run": (evaluate_cli, ["run", "dev-1", "--set", "dev", "--max-usd", "5"]),
    "evaluate grade": (evaluate_cli, ["grade", "dev-1"]),
    "questions check": (questions_cli, ["check"]),
    "role --check": (role, ["--check"]),
}
LEAK = "키 {}, 인증키 {}, 비밀번호 {}, {}"
MASKED = LEAK.format("***", "***", "***", "***")


@pytest.fixture
def secrets(agent_env: AgentDb, monkeypatch: pytest.MonkeyPatch) -> tuple[str, str, str, str]:
    """명령이 설정에서 읽는 비밀 값 넷: 모델 키, 공공데이터포털 인증키, 에이전트 계정과 적재 계정의 비밀번호."""
    monkeypatch.setenv("DATA_GO_KR_SERVICE_KEY", FAKE_KEY)
    loader_password = load_settings().db.password
    assert loader_password
    return FAKE_MODEL_KEY, FAKE_KEY, agent_env.password, loader_password


@pytest.mark.parametrize("command", COMMANDS)
def test_keys_and_passwords_are_masked_in_log_lines(
    command: str, secrets: tuple[str, str, str, str], monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    module, argv = COMMANDS[command]

    def leak(conn: object) -> None:
        raise AgentSetupError(LEAK.format(*secrets))

    monkeypatch.setattr(module, "check_agent_role", leak)
    assert module.main(argv) == 1
    printed = capsys.readouterr()
    assert MASKED in printed.err
    assert not any(secret in printed.out + printed.err for secret in secrets)


def test_role_masks_the_error_text_of_the_database(
    secrets: tuple[str, str, str, str], monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    """DB가 낸 오류 글은 로그 가리개와 따로 한 번 더 가린다(role.py). 접속 오류의 글에는 접속 정보가 섞일 수 있다."""

    def broken(owner: object, name: str, password: str | None) -> bool:
        raise psycopg.OperationalError(LEAK.format(*secrets) + "\n")

    monkeypatch.setattr(role, "ensure_agent_role", broken)
    assert role.main([]) == 1
    printed = capsys.readouterr()
    assert f"DB 오류: {MASKED}" in printed.err
    assert not any(secret in printed.out + printed.err for secret in secrets)
