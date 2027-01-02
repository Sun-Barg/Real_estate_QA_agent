"""테스트 공용 fixture.

- 테스트는 실제 API에 나가지 않는다. 진짜 네트워크를 쓰려 하면 _no_real_network가 막는다. 공공데이터포털 쪽
  (httpx), Claude API 쪽(anthropic SDK가 쓰는 httpx2), LangSmith 쪽(langsmith가 쓰는 requests)을 모두 막는다.
  LangSmith로는 보내지 않기로 했지만(결정 11), 그 차단이 깨졌을 때 테스트의 가짜 질문이 밖으로 나가지 않게 한다.
- 가짜 응답과 가짜 시계는 fakes.py에, 가짜 모델과 가짜 Claude API는 fake_model.py에 있다.
- DB 테스트는 .env의 PostgreSQL에 임시 스키마를 만들어 돌고 끝나면 지운다. 기존 표는 건드리지 않는다.
  DB에 연결하지 못하면 건너뛴다. REQA_REQUIRE_DB=1이면 건너뛰지 않고 실패한다.
- 에이전트 테스트는 그 임시 스키마에 임시 읽기 전용 계정(reqa_test_agent_...)을 만들어 쓰고 끝나면 지운다.
  계정을 만들려면 .env의 적재 계정이 계정을 만들 수 있어야 한다(Compose가 만든 계정은 superuser다).
  테스트가 중간에 강제로 끝나면 이 이름의 계정이 남을 수 있다. 남아도 권한은 지워진 임시 스키마의 것뿐이다.
"""

from __future__ import annotations

import logging
import os
import sys
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import httpx
import httpx2
import psycopg
import pytest
import requests
from fakes import FAKE_MODEL_KEY, FakeTime
from langsmith import utils as langsmith_utils
from psycopg import sql

from real_estate_qa_agent import db, paths
from real_estate_qa_agent.config import MODEL_KEY_ENV, load_settings
from real_estate_qa_agent.regions import SEOUL_GU
from real_estate_qa_agent.role import ensure_agent_role


@pytest.fixture(autouse=True)
def _no_real_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(self: object, request: httpx.Request | httpx2.Request) -> httpx.Response:
        raise RuntimeError(f"테스트에서 실제 네트워크를 쓰려고 했습니다: {request.url.host}")

    def refuse_requests(self: object, request: requests.PreparedRequest, **kwargs: object) -> requests.Response:
        raise RuntimeError(f"테스트에서 실제 네트워크를 쓰려고 했습니다: {request.url}")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", refuse)
    monkeypatch.setattr(httpx2.HTTPTransport, "handle_request", refuse)
    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", refuse_requests)


def _forget_langsmith_env() -> None:
    """langsmith가 기억해 둔 환경 변수 값을 지운다.

    langsmith는 환경 변수를 처음 읽은 값으로 기억한다(get_env_var의 lru_cache, 0.18.2에서 봄). 지우지 않으면 추적을
    일부러 켜 보는 시험 하나가 읽은 값이 남아, 그 뒤의 시험들이 추적이 켜진 채로 돈다.
    """
    getattr(langsmith_utils.get_env_var, "cache_clear", lambda: None)()


@pytest.fixture(autouse=True)
def _fake_model_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """모델 API와 추적에 관한 환경 변수를 테스트용으로 맞춘다.

    환경 변수가 .env보다 먼저라서, PC의 .env에 실제 모델 키가 있어도 테스트 안의 load_settings()는 가짜 키를
    읽는다. 이름은 코드가 읽는 것(MODEL_KEY_ENV)을 그대로 가져다 쓴다. 따로 적으면 코드의 이름이 바뀐 날부터 테스트가
    .env의 실제 키를 읽는다. SDK가 스스로 읽는 키(PC의 터미널에는 다른 과제의 ANTHROPIC_API_KEY가 있다. 2026-12-26에
    확인), 요청의 주소나 머리를 바꾸는 변수, LangSmith 추적 설정은 지운다(그것들을 일부러 켜 보는 시험은 따로 한다).
    """
    monkeypatch.setenv(MODEL_KEY_ENV, FAKE_MODEL_KEY)
    for name in (
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_BASE_URL",
        "ANTHROPIC_API_URL",
        "ANTHROPIC_AUTH_TOKEN",
        "ANTHROPIC_CUSTOM_HEADERS",
        "LANGSMITH_TRACING",
        "LANGSMITH_TRACING_V2",
        "LANGCHAIN_TRACING_V2",
        "LANGSMITH_API_KEY",
        "LANGCHAIN_API_KEY",
    ):
        monkeypatch.delenv(name, raising=False)
    _forget_langsmith_env()
    yield
    _forget_langsmith_env()


@pytest.fixture(autouse=True)
def runs_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """실행 기록이 쓰이는 폴더를 테스트마다 빈 임시 폴더로 바꾼다. 실제 기록(쓴 돈의 근거)에 가짜가 섞이지 않게 한다.

    코드는 이 폴더를 늘 paths.runs_dir()로 묻는다. 함수를 이름으로 가져다 쓰는 코드(from .paths import runs_dir)에는
    이 바꿈이 닿지 않으므로 tests/test_paths.py가 그런 줄이 없는지 본다.
    """
    folder = tmp_path / "runs"
    monkeypatch.setattr(paths, "runs_dir", lambda: folder)
    return folder


@pytest.fixture(autouse=True)
def causes_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """손으로 붙인 세부 원인을 읽는 폴더(이 판의 결과 폴더)도 임시 폴더로 바꾼다. 저장소의 results/에 있는 것이 섞이지 않게 한다."""
    folder = tmp_path / "causes"
    monkeypatch.setattr(paths, "results_dir", lambda: folder)
    return folder


@pytest.fixture(autouse=True)
def _restore_logging() -> Iterator[None]:
    """명령줄(main)을 부르는 시험이 바꾼 로그 설정을 되돌린다. main은 루트 로거의 처리기와 sys.excepthook을 갈아 끼운다."""
    root = logging.getLogger()
    names = ("httpx", "httpcore", "httpx2", "httpcore2", "anthropic")
    saved = (root.handlers[:], root.level, [logging.getLogger(name).level for name in names])
    hook = sys.excepthook
    yield
    sys.excepthook = hook
    root.handlers[:], root.level = saved[0], saved[1]
    for name, level in zip(names, saved[2], strict=True):
        logging.getLogger(name).setLevel(level)


@pytest.fixture
def fake_time() -> FakeTime:
    return FakeTime()


@contextmanager
def temporary_schema() -> Iterator[psycopg.Connection]:
    """임시 스키마를 만들어 그 안을 보는 연결을 주고, 끝나면 스키마를 지운다."""
    require = os.environ.get("REQA_REQUIRE_DB") == "1"
    settings = load_settings()
    try:
        conn = psycopg.connect(**settings.db.connect_kwargs(), autocommit=True)
    except Exception as exc:  # 비밀번호가 없거나 DB가 떠 있지 않은 경우
        if require:
            raise
        pytest.skip(f"PostgreSQL에 연결하지 못해 DB 테스트를 건너뜀: {exc}")
    schema = f"reqa_test_{uuid.uuid4().hex[:12]}"
    conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
    conn.execute(sql.SQL("SET search_path TO {}").format(sql.Identifier(schema)))
    try:
        yield conn
    finally:
        conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))
        conn.close()


@pytest.fixture
def db_conn() -> Iterator[psycopg.Connection]:
    with temporary_schema() as conn:
        yield conn


@dataclass(frozen=True)
class AgentDb:
    """임시 스키마와 그 안의 표만 읽을 수 있는 임시 계정."""

    owner: psycopg.Connection  # 적재 계정의 연결. search_path가 임시 스키마다.
    agent: psycopg.Connection  # 임시 읽기 전용 계정의 연결(autocommit). search_path가 임시 스키마다.
    schema: str
    user: str
    password: str

    def connect_agent(self) -> psycopg.Connection:
        """임시 계정으로 연결을 하나 더 연다. 닫는 것은 부른 쪽이 한다."""
        return _connect_as(self.user, self.password, self.schema)


def _connect_as(user: str, password: str, schema: str) -> psycopg.Connection:
    kwargs = {**load_settings().db.connect_kwargs(), "user": user, "password": password}
    return psycopg.connect(**kwargs, autocommit=True, options=f"-c search_path={schema}")


def drop_role(owner: psycopg.Connection, name: str) -> None:
    """테스트가 만든 계정을 지운다. 받은 권한을 먼저 거둬야 지워진다."""
    if owner.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (name,)).fetchone() is None:
        return
    role = sql.Identifier(name)
    owner.execute(sql.SQL("DROP OWNED BY {}").format(role))
    owner.execute(sql.SQL("DROP ROLE {}").format(role))


@contextmanager
def temporary_agent(owner: psycopg.Connection) -> Iterator[AgentDb]:
    """owner의 임시 스키마에 표를 만들고, 그것만 읽는 임시 계정의 연결을 준다. 끝나면 계정을 지운다."""
    db.ensure_schema(owner, SEOUL_GU)
    schema = owner.execute("SELECT current_schema()").fetchone()[0]
    user = f"reqa_test_agent_{uuid.uuid4().hex[:10]}"
    password = uuid.uuid4().hex  # 테스트마다 새로 만드는 값이다. 어디에도 적지 않는다.
    agent: psycopg.Connection | None = None
    try:
        ensure_agent_role(owner, user, password)
        agent = _connect_as(user, password, schema)
        yield AgentDb(owner=owner, agent=agent, schema=schema, user=user, password=password)
    finally:
        if agent is not None:
            agent.close()
        drop_role(owner, user)


@pytest.fixture
def agent_db(db_conn: psycopg.Connection) -> Iterator[AgentDb]:
    with temporary_agent(db_conn) as agent:
        yield agent


def use_agent_env(agent_db: AgentDb, monkeypatch: pytest.MonkeyPatch) -> None:
    """명령줄(main)이 임시 계정과 임시 스키마로 접속하게 환경 변수를 맞춘다.

    PGOPTIONS는 libpq가 읽는 변수다. 이 과정이 여는 모든 연결의 search_path를 임시 스키마로 돌린다.
    """
    monkeypatch.setenv("REQA_AGENT_USER", agent_db.user)
    monkeypatch.setenv("REQA_AGENT_PASSWORD", agent_db.password)
    monkeypatch.setenv("PGOPTIONS", f"-c search_path={agent_db.schema}")


@pytest.fixture
def agent_env(agent_db: AgentDb, monkeypatch: pytest.MonkeyPatch) -> AgentDb:
    use_agent_env(agent_db, monkeypatch)
    return agent_db
