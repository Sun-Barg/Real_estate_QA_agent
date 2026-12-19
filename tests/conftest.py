"""테스트 공용 fixture.

- 테스트는 실제 API에 나가지 않는다. 진짜 네트워크를 쓰려 하면 _no_real_network가 막는다.
- 가짜 응답과 가짜 시계는 fakes.py에 있다.
- DB 테스트는 .env의 PostgreSQL에 임시 스키마를 만들어 돌고 끝나면 지운다. 기존 표는 건드리지 않는다.
  DB에 연결하지 못하면 건너뛴다. REQA_REQUIRE_DB=1이면 건너뛰지 않고 실패한다.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator

import httpx
import psycopg
import pytest
from fakes import FakeTime
from psycopg import sql

from real_estate_qa_agent.config import load_settings


@pytest.fixture(autouse=True)
def _no_real_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(self: object, request: httpx.Request) -> httpx.Response:
        raise RuntimeError(f"테스트에서 실제 네트워크를 쓰려고 했습니다: {request.url.host}")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", refuse)


@pytest.fixture
def fake_time() -> FakeTime:
    return FakeTime()


@pytest.fixture
def db_conn() -> Iterator[psycopg.Connection]:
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
