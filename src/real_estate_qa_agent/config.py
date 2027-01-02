"""설정 읽기.

인증키(공공데이터포털, 법제처, 모델 API)와 DB 비밀번호는 환경 변수나 저장소에 올리지 않는 .env 파일에서만 읽는다.
같은 이름이 둘 다 있으면 환경 변수가 이긴다. .env는 저장소 맨 위의 것만 읽는다(paths.py). v0.2까지는 명령을 돌린
폴더부터 위로 찾아서, 다른 과제의 폴더에서 돌리면 그 과제의 .env를 읽었다.

모델 API의 키는 이 과제만의 이름 REQA_ANTHROPIC_API_KEY로 읽는다(작성자가 2026-12-26에 정함). SDK가 쓰는 이름
ANTHROPIC_API_KEY는 여러 과제가 함께 쓰는 이름이라, 다른 과제가 터미널에 넣어 둔 값이 .env의 값을 덮고 그 과제의
키로 요금이 나갈 수 있었다. 그 이름은 읽지 않고, 그 이름만 있을 때 대신 쓰지도 않는다.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from dotenv import dotenv_values

from . import paths
from .errors import IngestError

# 에이전트가 SQL을 실행할 때 쓰는 읽기 전용 계정의 기본 이름(v0.2 결정 3).
DEFAULT_AGENT_USER = "reqa_agent"
# 모델 API의 키를 읽는 이름과, 없을 때 보이는 글. 키가 필요한 명령(ask, evaluate run)이 같은 글을 쓴다.
MODEL_KEY_ENV = "REQA_ANTHROPIC_API_KEY"
MODEL_KEY_MISSING = (
    f"{MODEL_KEY_ENV}가 없습니다. .env에 적어 주세요. 다른 과제의 키와 섞이지 않게 이 이름만 읽습니다"
    "(ANTHROPIC_API_KEY로 적어 둔 값은 읽지 않습니다)."
)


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
    # 절대 경로다. RAW_DIR을 상대 경로로 적으면 저장소 맨 위에서 읽는다.
    raw_dir: Path
    # 없어도 된다. API에 실제로 요청해야 할 때만 필요하다. 앞의 것은 공공데이터포털(ingest fetch), 뒤의 것은 법제처(law fetch).
    service_key: str | None = field(default=None, repr=False)
    law_key: str | None = field(default=None, repr=False)
    # 없어도 된다. 모델 API를 실제로 불러야 할 때(ask)만 필요하다.
    model_key: str | None = field(default=None, repr=False)

    def secrets(self) -> tuple[str | None, ...]:
        """화면과 로그에서 가릴 값 전부. 모든 명령이 이것을 configure_logging에 넘긴다. 새 키를 더하면 여기에도 더한다."""
        return (self.model_key, self.service_key, self.law_key, self.agent_db.password, self.db.password)


def read_env() -> dict[str, str]:
    """저장소 맨 위의 .env 값 위에 환경 변수를 덮은 사전. .env의 ${...}는 풀지 않는다."""
    path = paths.repo_root() / ".env"
    values: dict[str, str] = {}
    if path.is_file():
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
        raw_dir=paths.from_root(get("RAW_DIR", "data/raw")),
        service_key=get("DATA_GO_KR_SERVICE_KEY"),
        law_key=get("LAW_GO_KR_OC"),
        model_key=get(MODEL_KEY_ENV),
    )
