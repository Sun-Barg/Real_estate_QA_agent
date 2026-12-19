"""설정 읽기.

인증키와 DB 비밀번호는 환경 변수나 저장소에 올리지 않는 .env 파일에서만 읽는다.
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


@dataclass(frozen=True)
class DbSettings:
    host: str
    port: int
    dbname: str
    user: str
    password: str | None = field(default=None, repr=False)

    def connect_kwargs(self) -> dict[str, Any]:
        """psycopg.connect()에 넘길 값. 비밀번호가 없으면 여기서 멈춘다."""
        if not self.password:
            raise IngestError("POSTGRES_PASSWORD가 없습니다. .env에 적어 주세요.")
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
    db: DbSettings
    raw_dir: Path
    # 없어도 된다. API에 실제로 요청해야 할 때만 필요하다.
    service_key: str | None = field(default=None, repr=False)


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

    return Settings(
        db=DbSettings(
            host=get("POSTGRES_HOST", "127.0.0.1"),
            port=port,
            dbname=get("POSTGRES_DB", "reqa"),
            user=get("POSTGRES_USER", "reqa"),
            password=get("POSTGRES_PASSWORD"),
        ),
        raw_dir=Path(get("RAW_DIR", "data/raw")),
        service_key=get("DATA_GO_KR_SERVICE_KEY"),
    )
