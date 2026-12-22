"""설정 읽기.

인증키(공공데이터포털, 모델 API)와 DB 비밀번호는 환경 변수나 저장소에 올리지 않는 .env 파일에서만 읽는다.
같은 이름이 둘 다 있으면 환경 변수가 이긴다. .env는 명령을 실행한 폴더부터 위로 찾는다.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from dotenv import dotenv_values, find_dotenv

from .errors import IngestError


# 에이전트가 SQL을 실행할 때 쓰는 읽기 전용 계정의 기본 이름(v0.2 결정 3).
DEFAULT_AGENT_USER = "reqa_agent"


@dataclass(frozen=True)
class DbSettings:
    host: str
    port: int
    dbname: str
    user: str
    password: str | None = field(default=None, repr=False)
    # 비밀번호가 없을 때 어느 값을 채우라고 알릴지. 계정마다 .env의 이름이 다르다.
    password_env: str = "POSTGRES_PASSWORD"

    def connect_kwargs(self) -> dict[str, Any]:
        """psycopg.connect()에 넘길 값. 비밀번호가 없으면 여기서 멈춘다."""
        if not self.password:
            raise IngestError(f"{self.password_env}가 없습니다. .env에 적어 주세요.")
        return {
            "host": self.host,
            "port": self.port,
            "dbname": self.dbname,
            "user": self.user,
            "password": self.password,
            "connect_timeout": 5,
        }


@dataclass(frozen=True)
class Settings:
    # 적재에 쓰는 계정. 표를 만들고 고칠 수 있다.
    db: DbSettings
    # 에이전트가 쓰는 읽기 전용 계정. 호스트, 포트, DB 이름은 db와 같다.
    agent_db: DbSettings
    raw_dir: Path
    # 없어도 된다. API에 실제로 요청해야 할 때만 필요하다.
    service_key: str | None = field(default=None, repr=False)
    # 없어도 된다. 모델 API를 실제로 불러야 할 때(ask)만 필요하다.
    model_key: str | None = field(default=None, repr=False)


def read_env() -> dict[str, str]:
    """.env 값 위에 환경 변수를 덮은 사전. .env의 ${...}는 풀지 않는다."""
    path = find_dotenv(usecwd=True)
    values: dict[str, str] = {}
    if path:
        values.update({k: v for k, v in dotenv_values(path, interpolate=False).items() if v is not None})
    values.update(os.environ)
    return values


def load_settings(env: Mapping[str, str] | None = None) -> Settings:
    env = read_env() if env is None else env

    def get(name: str, default: str | None = None) -> str | None:
        value = env.get(name, "").strip()
        return value or default

    port_text = get("POSTGRES_PORT", "5432")
    try:
        port = int(port_text)
    except ValueError:
        raise IngestError(f"POSTGRES_PORT가 숫자가 아닙니다: {port_text!r}") from None

    host = get("POSTGRES_HOST", "127.0.0.1")
    dbname = get("POSTGRES_DB", "reqa")
    return Settings(
        db=DbSettings(
            host=host,
            port=port,
            dbname=dbname,
            user=get("POSTGRES_USER", "reqa"),
            password=get("POSTGRES_PASSWORD"),
        ),
        agent_db=DbSettings(
            host=host,
            port=port,
            dbname=dbname,
            user=get("REQA_AGENT_USER", DEFAULT_AGENT_USER),
            password=get("REQA_AGENT_PASSWORD"),
            password_env="REQA_AGENT_PASSWORD",
        ),
        raw_dir=Path(get("RAW_DIR", "data/raw")),
        service_key=get("DATA_GO_KR_SERVICE_KEY"),
        model_key=get("ANTHROPIC_API_KEY"),
    )
