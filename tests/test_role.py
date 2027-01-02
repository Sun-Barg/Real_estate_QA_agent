"""읽기 전용 계정 시험: 만들기, 다시 맞추기, 실제로 할 수 있는 것, 어긋난 권한 알아보기.

임시 스키마와 임시 계정으로 돈다(conftest.py의 agent_db). 계정 이름은 테스트마다 새로 만든다.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from dataclasses import replace
from typing import Any

import psycopg
import pytest
from conftest import AgentDb, drop_role
from fakes import FAKE_AGENT_PASSWORD
from psycopg import sql

from real_estate_qa_agent import role
from real_estate_qa_agent.errors import AgentSetupError
from real_estate_qa_agent.role import (
    AGENT_RELATIONS,
    agent_role_problems,
    check_agent_role,
    ensure_agent_role,
)


def test_new_role_has_only_select_on_the_three_relations(agent_db: AgentDb) -> None:
    assert agent_role_problems(agent_db.agent) == []
    check_agent_role(agent_db.agent)
    for relation in AGENT_RELATIONS:
        agent_db.agent.execute(sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(relation)))


@pytest.mark.parametrize(
    "statement",
    [
        "SELECT count(*) FROM load_log",
        "INSERT INTO region (lawd_cd, sido_nm, sgg_nm) VALUES ('99999', 'x', 'y')",
        "UPDATE region SET sgg_nm = 'x'",
        "DELETE FROM apt_trade",
        "TRUNCATE apt_trade",
        "CREATE TABLE scratch (x int)",
        "DROP VIEW apt_trade_not_cancelled",
    ],
)
def test_role_cannot_write_or_read_other_tables(agent_db: AgentDb, statement: str) -> None:
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        agent_db.agent.execute(statement)


def test_ensure_is_repeatable_and_reports_creation(agent_db: AgentDb) -> None:
    # agent_db가 이미 한 번 만들었다. 다시 부르면 새로 만들지 않고(False) 권한이 그대로다.
    assert ensure_agent_role(agent_db.owner, agent_db.user, agent_db.password) is False
    assert agent_role_problems(agent_db.agent) == []


def test_password_is_stored_as_a_scram_verifier(agent_db: AgentDb) -> None:
    stored = agent_db.owner.execute(
        "SELECT rolpassword FROM pg_authid WHERE rolname = %s", (agent_db.user,)
    ).fetchone()[0]
    assert stored.startswith("SCRAM-SHA-256$")
    assert agent_db.password not in stored


def test_password_is_sent_as_a_scram_verifier_not_as_text(agent_db: AgentDb, monkeypatch: pytest.MonkeyPatch) -> None:
    """서버로 가는 문장에 비밀번호가 그대로 실리지 않는다(서버 로그나 pg_stat_activity에 남지 않게).

    서버는 글자로 받은 비밀번호도 SCRAM 검증값으로 바꿔 저장하므로 저장된 값만 봐서는 가려지지 않는다.
    그래서 연결이 보내는 문장을 적어 두고 본다. 만들 때(CREATE ROLE)와 되돌릴 때(ALTER ROLE)를 모두 본다.
    """
    sent: list[str] = []
    real_execute = psycopg.Connection.execute

    def recording_execute(self: psycopg.Connection, query: Any, *args: Any, **kwargs: Any) -> Any:
        sent.append(query.as_string(self) if isinstance(query, sql.Composable) else str(query))
        return real_execute(self, query, *args, **kwargs)

    monkeypatch.setattr(psycopg.Connection, "execute", recording_execute)
    name = f"reqa_test_agent_{uuid.uuid4().hex[:10]}"
    try:
        assert ensure_agent_role(agent_db.owner, name, FAKE_AGENT_PASSWORD) is True
        assert ensure_agent_role(agent_db.owner, name, FAKE_AGENT_PASSWORD) is False
    finally:
        drop_role(agent_db.owner, name)
    with_password = [statement for statement in sent if "PASSWORD" in statement]
    assert [statement.split()[0] for statement in with_password] == ["CREATE", "ALTER"]
    assert all("SCRAM-SHA-256$" in statement for statement in with_password)
    assert not any(FAKE_AGENT_PASSWORD in statement for statement in sent)


@pytest.mark.parametrize(
    ("grant", "expected"),
    [
        ("GRANT SELECT ON load_log TO {}", "load_log의 SELECT"),
        ("GRANT INSERT ON apt_trade TO {}", "apt_trade의 INSERT"),
        ("GRANT UPDATE (apt_nm) ON apt_trade TO {}", "apt_trade의 UPDATE"),  # 열 하나에만 준 것도 잡는다
        ("GRANT DELETE ON apt_trade TO {}", "apt_trade의 DELETE"),
        ("GRANT TRUNCATE ON apt_trade TO {}", "apt_trade의 TRUNCATE"),
        ("GRANT REFERENCES ON region TO {}", "region의 REFERENCES"),
        ("GRANT TRIGGER ON apt_trade TO {}", "apt_trade의 TRIGGER"),
        ("GRANT MAINTAIN ON apt_trade TO {}", "apt_trade의 MAINTAIN"),
        ("GRANT SELECT ON load_log TO PUBLIC", "load_log의 SELECT"),  # 모두에게 준 것도 잡는다
        ("GRANT CREATE ON SCHEMA {schema} TO {}", "표를 만들 수 있습니다"),
    ],
)
def test_extra_privileges_are_noticed_and_reset(agent_db: AgentDb, grant: str, expected: str) -> None:
    statement = sql.SQL(grant).format(sql.Identifier(agent_db.user), schema=sql.Identifier(agent_db.schema))
    agent_db.owner.execute(statement)
    problems = agent_role_problems(agent_db.agent)
    assert any(expected in problem for problem in problems), problems
    with pytest.raises(AgentSetupError, match="정한 것과 다릅니다"):
        check_agent_role(agent_db.agent)

    if "PUBLIC" not in grant:
        # 계정에 직접 준 것은 다시 맞추면 없어진다. PUBLIC에 준 것은 계정의 것이 아니라 남는다(확인이 계속 잡는다).
        ensure_agent_role(agent_db.owner, agent_db.user, agent_db.password)
        assert agent_role_problems(agent_db.agent) == []


@pytest.fixture
def other_schema(agent_db: AgentDb) -> Iterator[str]:
    """표 하나가 든 다른 임시 스키마. 지금 스키마(agent_db.schema)는 그대로다."""
    name = f"reqa_test_other_{uuid.uuid4().hex[:10]}"
    agent_db.owner.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(name)))
    try:
        agent_db.owner.execute(sql.SQL("CREATE TABLE {} (x int)").format(sql.Identifier(name, "elsewhere")))
        yield name
    finally:
        agent_db.owner.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(name)))


@pytest.mark.parametrize(
    ("grant", "expected", "cleared_by_a_new_account"),
    [
        ("GRANT SELECT ON {other}.elsewhere TO {agent}", "elsewhere의 SELECT", True),
        ("GRANT CREATE ON SCHEMA {other} TO {agent}", "표를 만들 수 있습니다: {other}", True),
        ("GRANT CREATE ON DATABASE {database} TO {agent}", "데이터베이스에 스키마를 만들 수 있습니다", True),
        ("GRANT SELECT ON {other}.elsewhere TO PUBLIC", "elsewhere의 SELECT", False),
    ],
)
def test_what_a_reset_cannot_fix_is_explained(
    agent_db: AgentDb, other_schema: str, grant: str, expected: str, cleared_by_a_new_account: bool
) -> None:
    """확인은 모든 스키마와 DB의 권한을 보는데 다시 맞추기는 지금 스키마의 것만 거둔다.

    v0.3까지는 이때도 role을 돌리라고만 해서, 돌린 뒤에 같은 글로 다시 멈췄다. 오류 글이 말하는 두 길(새 계정, PUBLIC에서
    거두기)이 실제로 듣는지도 본다.
    """
    names = {
        "other": sql.Identifier(other_schema),
        "agent": sql.Identifier(agent_db.user),
        "database": sql.Identifier(agent_db.owner.info.dbname),
    }
    expected = expected.replace("{other}", other_schema)
    agent_db.owner.execute(sql.SQL(grant).format(**names))
    ensure_agent_role(agent_db.owner, agent_db.user, agent_db.password)
    with pytest.raises(AgentSetupError) as caught:
        check_agent_role(agent_db.agent)
    message = str(caught.value)
    assert expected in message
    assert "지금 스키마에서 이 계정에 직접 준 권한만 다시 맞춥니다" in message
    assert "REQA_AGENT_USER에 새 이름을 적고" in message and "REVOKE ... FROM PUBLIC" in message

    renamed = replace(agent_db, user=f"reqa_test_agent_{uuid.uuid4().hex[:10]}")
    try:
        ensure_agent_role(renamed.owner, renamed.user, renamed.password)
        with renamed.connect_agent() as fresh:
            assert any(expected in problem for problem in agent_role_problems(fresh)) is not cleared_by_a_new_account
            if not cleared_by_a_new_account:
                agent_db.owner.execute(sql.SQL("REVOKE SELECT ON {other}.elsewhere FROM PUBLIC").format(**names))
            assert agent_role_problems(fresh) == []
    finally:
        drop_role(agent_db.owner, renamed.user)


def test_missing_select_is_noticed(agent_db: AgentDb) -> None:
    agent_db.owner.execute(sql.SQL("REVOKE SELECT ON region FROM {}").format(sql.Identifier(agent_db.user)))
    assert any("region의 SELECT 권한이 없습니다" in problem for problem in agent_role_problems(agent_db.agent))


def test_membership_in_another_role_is_noticed(agent_db: AgentDb) -> None:
    group = f"reqa_test_group_{uuid.uuid4().hex[:10]}"
    agent_db.owner.execute(sql.SQL("CREATE ROLE {} NOLOGIN").format(sql.Identifier(group)))
    try:
        agent_db.owner.execute(sql.SQL("GRANT {} TO {}").format(sql.Identifier(group), sql.Identifier(agent_db.user)))
        ensure_agent_role(agent_db.owner, agent_db.user, agent_db.password)  # 다시 맞춰도 소속은 남는다
        assert any(group in problem for problem in agent_role_problems(agent_db.agent))
    finally:
        drop_role(agent_db.owner, group)


def test_loader_account_fails_the_check(agent_db: AgentDb) -> None:
    """REQA_AGENT_USER에 적재 계정을 적어 버린 경우. 관리 권한과 정한 것 밖의 권한이 모두 보인다."""
    problems = agent_role_problems(agent_db.owner)
    assert any("관리 권한" in problem for problem in problems)
    assert any("정한 것 밖의 권한" in problem for problem in problems)


@pytest.mark.parametrize("name", ["Reqa_Agent", "reqa agent", 'x"; DROP ROLE reqa; --', "1abc", "", "a" * 64])
def test_role_name_must_be_a_plain_identifier(agent_db: AgentDb, name: str) -> None:
    with pytest.raises(AgentSetupError, match="REQA_AGENT_USER"):
        ensure_agent_role(agent_db.owner, name, "x")


@pytest.mark.parametrize("password", [None, ""])
def test_password_is_required(agent_db: AgentDb, password: str | None) -> None:
    with pytest.raises(AgentSetupError, match="REQA_AGENT_PASSWORD"):
        ensure_agent_role(agent_db.owner, "reqa_test_agent_never_made", password)
    assert (
        agent_db.owner.execute("SELECT 1 FROM pg_roles WHERE rolname = 'reqa_test_agent_never_made'").fetchone() is None
    )


def test_loader_account_cannot_be_the_agent(agent_db: AgentDb) -> None:
    owner = agent_db.owner.execute("SELECT current_user").fetchone()[0]
    with pytest.raises(AgentSetupError, match="적재 계정"):
        ensure_agent_role(agent_db.owner, owner, "x")


def test_existing_admin_role_is_left_alone(agent_db: AgentDb) -> None:
    name = f"reqa_test_admin_{uuid.uuid4().hex[:10]}"
    agent_db.owner.execute(sql.SQL("CREATE ROLE {} NOLOGIN CREATEDB").format(sql.Identifier(name)))
    try:
        with pytest.raises(AgentSetupError, match="건드리지 않았습니다"):
            ensure_agent_role(agent_db.owner, name, "x")
        kept = agent_db.owner.execute(
            "SELECT rolcreatedb, rolcanlogin FROM pg_roles WHERE rolname = %s", (name,)
        ).fetchone()
        assert kept == (True, False)
    finally:
        drop_role(agent_db.owner, name)


def test_role_needs_the_tables_first(db_conn: psycopg.Connection) -> None:
    name = f"reqa_test_agent_{uuid.uuid4().hex[:10]}"
    with pytest.raises(AgentSetupError, match="ingest load"):
        ensure_agent_role(db_conn, name, "x")  # 표를 만들지 않은 빈 스키마
    assert db_conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (name,)).fetchone() is None


def test_command_creates_then_checks(agent_env: AgentDb, monkeypatch: pytest.MonkeyPatch) -> None:
    """명령줄: 계정이 없으면 만들고 확인한다. 다시 돌리면 되돌리고 확인한다. --check는 확인만 한다."""
    name = f"reqa_test_agent_{uuid.uuid4().hex[:10]}"
    monkeypatch.setenv("REQA_AGENT_USER", name)
    try:
        assert role.main(["--check"]) == 1  # 아직 없는 계정으로는 접속하지 못한다
        assert role.main([]) == 0
        # 명령이 임시 스키마에서 돌았는지 본다. 권한은 임시 스키마의 표에만 생겼다.
        granted = agent_env.owner.execute(
            "SELECT n.nspname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE c.relname = 'apt_trade' AND has_table_privilege(%s, c.oid, 'SELECT')",
            (name,),
        ).fetchall()
        assert granted == [(agent_env.schema,)]
        assert role.main([]) == 0
        assert role.main(["--check"]) == 0
        agent_env.owner.execute(sql.SQL("GRANT SELECT ON load_log TO {}").format(sql.Identifier(name)))
        assert role.main(["--check"]) == 1  # 확인만 하므로 고치지 않고 알린다
        assert role.main([]) == 0
    finally:
        drop_role(agent_env.owner, name)


def test_command_never_prints_the_password(agent_env: AgentDb, monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    monkeypatch.setenv("REQA_AGENT_USER", "Bad Name")
    assert role.main([]) == 1
    assert role.main(["--check"]) == 1
    printed = capsys.readouterr()
    assert agent_env.password not in printed.out + printed.err
