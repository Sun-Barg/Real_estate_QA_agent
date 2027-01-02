"""에이전트가 쓰는 읽기 전용 DB 계정을 만들고 확인한다(v0.2 결정 3의 제한 ①).

    uv run python -m real_estate_qa_agent.role           # 계정을 만들거나 권한을 정한 대로 되돌리고, 확인한다
    uv run python -m real_estate_qa_agent.role --check   # 에이전트 계정으로 접속해 확인만 한다

계정 이름과 비밀번호는 .env의 REQA_AGENT_USER(기본 reqa_agent), REQA_AGENT_PASSWORD에서 읽는다.
계정을 만드는 일은 적재 계정(POSTGRES_USER)의 연결로 한다. Compose가 만든 적재 계정은 superuser라 계정을
만들 수 있다. 네트워크와 모델 키는 쓰지 않는다.

이 계정이 가진 것은 apt_trade, apt_trade_not_cancelled, region의 SELECT뿐이다. 모델이 쓴 SQL이 그대로
실행되므로, 프롬프트가 무엇을 시키든 DB가 쓰기와 다른 표 읽기를 거절하게 하는 것이 바닥의 방어선이다.
load_log(적재 기록)는 답에 쓰이지 않아 주지 않는다.

권한을 주는 것(ensure_agent_role)과 확인하는 것(agent_role_problems)을 따로 둔다. 확인은 에이전트 계정의
연결에서 "지금 이 연결이 실제로 할 수 있는 것"을 묻는다. .env의 REQA_AGENT_USER에 적재 계정을 적어 버렸거나
누가 권한을 더 준 경우처럼, 만든 뒤에 달라진 것도 실행할 때마다 잡으려는 것이다.
"""

from __future__ import annotations

import argparse
import logging
import re
import sys
from collections.abc import Sequence

import psycopg
from psycopg import sql

from . import db
from .config import load_settings
from .errors import AgentSetupError, IngestError
from .logs import configure_logging, redact

log = logging.getLogger("real_estate_qa_agent")

# 에이전트가 읽을 수 있는 표와 뷰. 프롬프트 글(prompts/의 가장 새 판)이 설명하는 것과 같아야 하고, 테스트가 확인한다.
AGENT_RELATIONS: tuple[str, ...] = ("apt_trade", "apt_trade_not_cancelled", "region")

# 계정 이름으로 받는 모양. 따옴표가 필요 없는 소문자 이름만 받아, 이름이 SQL에 끼어들 여지를 없앤다.
_ROLE_NAME = re.compile(r"[a-z_][a-z0-9_]{0,62}")

# 계정에 주지 않는 속성. CREATE ROLE과 ALTER ROLE에 함께 적는다.
_ROLE_OPTIONS = "LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS NOINHERIT"

# 표와 뷰에 대해 확인하는 권한. MAINTAIN은 PostgreSQL 17부터 있다(이 과제의 이미지는 18).
# SELECT, INSERT, UPDATE, REFERENCES는 열 단위로도 줄 수 있어 has_any_column_privilege로 본다.
_PRIVILEGE_SQL = """
SELECT n.nspname, c.relname, p.privilege
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
CROSS JOIN (VALUES ('SELECT'), ('INSERT'), ('UPDATE'), ('DELETE'),
                   ('TRUNCATE'), ('REFERENCES'), ('TRIGGER'), ('MAINTAIN')) AS p (privilege)
WHERE c.relkind IN ('r', 'p', 'v', 'm', 'f')
  AND n.nspname <> 'information_schema'
  AND n.nspname NOT LIKE 'pg\\_%'
  AND CASE WHEN p.privilege IN ('SELECT', 'INSERT', 'UPDATE', 'REFERENCES')
           THEN has_any_column_privilege(c.oid, p.privilege)
           ELSE has_table_privilege(c.oid, p.privilege) END
ORDER BY 1, 2, 3
"""


def ensure_agent_role(conn: psycopg.Connection, name: str, password: str | None) -> bool:
    """읽기 전용 계정을 만든다. 이미 있으면 비밀번호와 권한을 정한 대로 되돌린다. 새로 만들었으면 True.

    conn은 표를 가진 계정의 연결이고, 권한은 그 연결의 지금 스키마(current_schema())에 준다.
    몇 번을 불러도 결과가 같다.
    """
    if not _ROLE_NAME.fullmatch(name):
        raise AgentSetupError(
            f"REQA_AGENT_USER는 영문 소문자, 숫자, 밑줄로만 적어 주세요(63자까지, 숫자로 시작하지 않게): {name!r}"
        )
    if not password:
        raise AgentSetupError("REQA_AGENT_PASSWORD가 없습니다. .env에 적어 주세요.")
    owner, schema = conn.execute("SELECT current_user, current_schema()").fetchone()
    if name == owner:
        raise AgentSetupError(
            f"REQA_AGENT_USER가 적재 계정({owner})과 같습니다. 읽기 전용 계정은 다른 이름이어야 합니다."
        )
    missing = [relation for relation in AGENT_RELATIONS if not db.table_columns(conn, relation)]
    if missing:
        raise AgentSetupError(
            f"DB에 {', '.join(missing)}이(가) 없습니다. 먼저 python -m real_estate_qa_agent.ingest load를 돌리세요."
        )
    existing = conn.execute(
        "SELECT rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls "
        "FROM pg_roles WHERE rolname = %s",
        (name,),
    ).fetchone()
    if existing is not None and existing[0]:
        # 관리 권한을 가진 남의 계정일 수 있다. 속성을 깎아 버리지 않고 멈춘다.
        raise AgentSetupError(
            f"계정 {name}이(가) 이미 있고 관리 권한(superuser, createdb, createrole 등)을 갖고 있습니다. "
            "이 계정은 건드리지 않았습니다. REQA_AGENT_USER에 다른 이름을 적어 주세요."
        )

    # 비밀번호를 그대로 보내면 서버 로그나 pg_stat_activity에 남을 수 있다. psql의 \password처럼
    # libpq로 SCRAM 검증값을 만들어 그 값을 보낸다.
    verifier = conn.pgconn.encrypt_password(password.encode(), name.encode(), b"scram-sha-256").decode()
    role, schema_id = sql.Identifier(name), sql.Identifier(schema)
    statement = "ALTER ROLE {} WITH " if existing is not None else "CREATE ROLE {} WITH "
    with conn.transaction():
        conn.execute(sql.SQL(statement + _ROLE_OPTIONS + " PASSWORD {}").format(role, sql.Literal(verifier)))
        # 예전에 준 것이 남아 있어도 정한 것만 남게, 모두 거둔 뒤 다시 준다.
        conn.execute(sql.SQL("REVOKE ALL ON ALL TABLES IN SCHEMA {} FROM {}").format(schema_id, role))
        conn.execute(sql.SQL("REVOKE ALL ON SCHEMA {} FROM {}").format(schema_id, role))
        conn.execute(sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(schema_id, role))
        conn.execute(
            sql.SQL("GRANT SELECT ON {} TO {}").format(
                sql.SQL(", ").join(sql.Identifier(relation) for relation in AGENT_RELATIONS), role
            )
        )
    return existing is None


def agent_role_problems(conn: psycopg.Connection) -> list[str]:
    """이 연결의 계정이 '세 표의 SELECT만 가진 계정'과 다른 점. 같으면 빈 목록.

    conn은 에이전트 계정의 연결이다. 권한 함수(has_*_privilege)는 PUBLIC에 준 것, 다른 역할을 거쳐 받은 것,
    소유자라서 가진 것을 모두 합쳐 실제로 되는지를 답하므로, 어떤 길로 권한이 생겼든 여기서 보인다.
    시퀀스와 함수의 권한은 보지 않는다(쓰기는 읽기 전용 트랜잭션이 따로 막는다).
    """
    user, schema = conn.execute("SELECT current_user, current_schema()").fetchone()
    if schema is None:
        return [f"계정 {user}이(가) 쓸 수 있는 스키마가 없습니다(search_path의 스키마에 USAGE 권한이 없음)."]
    problems = []
    attributes = conn.execute(
        "SELECT rolsuper, rolcreatedb, rolcreaterole, rolreplication, rolbypassrls "
        "FROM pg_roles WHERE rolname = current_user"
    ).fetchone()
    names = ("superuser", "createdb", "createrole", "replication", "bypassrls")
    held = [label for label, value in zip(names, attributes, strict=True) if value]
    if held:
        problems.append(f"계정 {user}이(가) 관리 권한을 갖고 있습니다: {', '.join(held)}.")
    memberships = conn.execute(
        "SELECT granted.rolname FROM pg_auth_members m "
        "JOIN pg_roles granted ON granted.oid = m.roleid "
        "JOIN pg_roles me ON me.oid = m.member "
        "WHERE me.rolname = current_user ORDER BY 1"
    ).fetchall()
    if memberships:
        problems.append(f"계정 {user}이(가) 다른 역할에 들어 있습니다: {', '.join(row[0] for row in memberships)}.")

    found = {(row[0], row[1], row[2]) for row in conn.execute(_PRIVILEGE_SQL)}
    expected = {(schema, relation, "SELECT") for relation in AGENT_RELATIONS}
    for _, relation, _ in sorted(expected - found):
        problems.append(f"{schema}.{relation}의 SELECT 권한이 없습니다.")
    for extra_schema, relation, privilege in sorted(found - expected):
        problems.append(f"정한 것 밖의 권한이 있습니다: {extra_schema}.{relation}의 {privilege}.")

    creatable = conn.execute(
        "SELECT nspname FROM pg_namespace "
        "WHERE nspname <> 'information_schema' AND nspname NOT LIKE 'pg\\_%' "
        "AND has_schema_privilege(oid, 'CREATE') ORDER BY 1"
    ).fetchall()
    if creatable:
        problems.append(f"스키마에 표를 만들 수 있습니다: {', '.join(row[0] for row in creatable)}.")
    if conn.execute("SELECT has_database_privilege(current_database(), 'CREATE')").fetchone()[0]:
        problems.append("데이터베이스에 스키마를 만들 수 있습니다.")
    return problems


def check_agent_role(conn: psycopg.Connection) -> None:
    """agent_role_problems()가 무엇이든 찾으면 AgentSetupError로 멈춘다. 에이전트를 돌리기 전에 부른다.

    확인은 모든 스키마를 보는데 ensure_agent_role()은 지금 스키마의 권한만 거둔다. 그래서 오류 글에 role이 고치지 못하는
    것과 그때 할 일을 함께 적는다.
    """
    problems = agent_role_problems(conn)
    if problems:
        raise AgentSetupError(
            "에이전트 계정의 권한이 정한 것과 다릅니다. "
            + " ".join(problems)
            + " 먼저 python -m real_estate_qa_agent.role 을 돌리세요. role은 지금 스키마에서 이 계정에 직접 준 권한만 다시 "
            "맞춥니다. 돌려도 남는 것(다른 스키마나 데이터베이스에 준 권한, 다른 역할에 들어 있는 것, 관리 권한)은 .env의 "
            "REQA_AGENT_USER에 새 이름을 적고 role을 다시 돌리면 없어집니다. 모두에게(PUBLIC) 준 권한은 새 계정에도 "
            "남으니 적재 계정으로 거두세요(REVOKE ... FROM PUBLIC)."
        )


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m real_estate_qa_agent.role",
        description="에이전트가 쓰는 읽기 전용 DB 계정을 만들고 권한을 확인한다. 네트워크와 모델 키를 쓰지 않는다.",
    )
    parser.add_argument("--check", action="store_true", help="계정을 만들거나 고치지 않고 권한만 확인한다")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    settings = load_settings()
    configure_logging(settings.secrets())
    name = settings.agent_db.user
    try:
        if not args.check:
            with db.connect(settings.db) as owner:
                created = ensure_agent_role(owner, name, settings.agent_db.password)
            log.info("읽기 전용 계정 %s을(를) %s.", name, "만들었습니다" if created else "정한 권한으로 되돌렸습니다")
        with db.connect(settings.agent_db) as agent:
            check_agent_role(agent)
        log.info("계정 %s 확인: %s의 SELECT만 갖고 있습니다.", name, ", ".join(AGENT_RELATIONS))
    except IngestError as exc:
        log.error("%s", exc)
        return 1
    except psycopg.Error as exc:
        log.error("DB 오류: %s", redact(str(exc).strip(), settings.secrets()))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
