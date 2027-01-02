"""설정 읽기 시험. 실제 .env와 환경 변수를 읽지 않게 값을 직접 넘긴다."""

from __future__ import annotations

from dataclasses import fields
from pathlib import Path

import pytest
from dotenv import dotenv_values
from fakes import (
    FAKE_AGENT_PASSWORD,
    FAKE_DB_PASSWORD,
    FAKE_KEY,
    FAKE_LAW_KEY,
    FAKE_MODEL_KEY,
    FAKE_OTHER_MODEL_KEY,
)

from real_estate_qa_agent.config import MODEL_KEY_ENV, DbSettings, Settings, load_settings
from real_estate_qa_agent.errors import IngestError

REPO = Path(__file__).resolve().parents[1]

FULL = {
    "POSTGRES_HOST": "db.example.invalid",
    "POSTGRES_PORT": "6543",
    "POSTGRES_DB": "other",
    "POSTGRES_USER": "loader",
    "POSTGRES_PASSWORD": FAKE_DB_PASSWORD,
    "REQA_AGENT_USER": "reader",
    "REQA_AGENT_PASSWORD": FAKE_AGENT_PASSWORD,
    "DATA_GO_KR_SERVICE_KEY": FAKE_KEY,
    "LAW_GO_KR_OC": FAKE_LAW_KEY,
    "REQA_ANTHROPIC_API_KEY": FAKE_MODEL_KEY,
    "RAW_DIR": "somewhere/raw",
}


def test_defaults_when_nothing_is_set() -> None:
    settings = load_settings({})
    assert (settings.db.host, settings.db.port, settings.db.dbname, settings.db.user) == (
        "127.0.0.1",
        5432,
        "reqa",
        "reqa",
    )
    assert settings.agent_db.user == "reqa_agent"
    assert settings.raw_dir == REPO / "data" / "raw"  # 명령을 돌린 폴더가 아니라 저장소 맨 위에서 구한다
    # 키와 비밀번호는 없어도 읽기는 된다. 필요한 명령이 쓸 때 멈춘다.
    assert set(settings.secrets()) == {None}


def test_every_hidden_setting_is_listed_as_a_secret() -> None:
    """화면에 찍히지 않게 repr에서 뺀 값(키와 비밀번호)은 모두 가릴 값의 목록에도 있어야 한다.

    새 키를 더하면서 secrets()에 적는 것을 잊으면 여기서 걸린다. 그 목록은 모든 명령이 로그 가리개에 넘긴다.
    """
    settings = load_settings(FULL)
    hidden = [getattr(settings, field.name) for field in fields(Settings) if not field.repr]
    for account in (settings.db, settings.agent_db):
        hidden += [getattr(account, field.name) for field in fields(DbSettings) if not field.repr]
    assert sorted(hidden) == sorted([FAKE_KEY, FAKE_LAW_KEY, FAKE_MODEL_KEY, FAKE_DB_PASSWORD, FAKE_AGENT_PASSWORD])
    assert sorted(settings.secrets()) == sorted(hidden)


def test_agent_account_uses_the_same_host_port_and_database() -> None:
    settings = load_settings(FULL)
    assert settings.db.connect_kwargs() == {
        "host": "db.example.invalid",
        "port": 6543,
        "dbname": "other",
        "user": "loader",
        "password": FAKE_DB_PASSWORD,
        "connect_timeout": 5,
    }
    assert settings.agent_db.connect_kwargs() == {
        **settings.db.connect_kwargs(),
        "user": "reader",
        "password": FAKE_AGENT_PASSWORD,
    }
    assert (settings.service_key, settings.law_key, settings.model_key) == (FAKE_KEY, FAKE_LAW_KEY, FAKE_MODEL_KEY)
    assert settings.raw_dir == REPO / "somewhere" / "raw"


def test_model_key_has_a_name_of_this_project_alone() -> None:
    """작성자가 2026-12-26에 정했다. SDK의 이름 ANTHROPIC_API_KEY는 여러 과제가 함께 써서 다른 과제의 키가 읽혔다."""
    assert MODEL_KEY_ENV == "REQA_ANTHROPIC_API_KEY"
    old_name = {"ANTHROPIC_API_KEY": FAKE_OTHER_MODEL_KEY}
    assert load_settings(old_name).model_key is None  # 옛 이름으로 넘어가 읽지 않는다
    assert load_settings(old_name | {"REQA_ANTHROPIC_API_KEY": FAKE_MODEL_KEY}).model_key == FAKE_MODEL_KEY


def test_absolute_raw_dir_is_kept(tmp_path: Path) -> None:
    assert load_settings({"RAW_DIR": str(tmp_path / "raw")}).raw_dir == tmp_path / "raw"


def test_missing_password_names_the_variable_to_fill_in() -> None:
    settings = load_settings({})
    with pytest.raises(IngestError, match="POSTGRES_PASSWORD가 없습니다"):
        settings.db.connect_kwargs()
    with pytest.raises(IngestError, match="REQA_AGENT_PASSWORD가 없습니다"):
        settings.agent_db.connect_kwargs()


def test_blank_values_count_as_missing() -> None:
    settings = load_settings({"REQA_ANTHROPIC_API_KEY": "  ", "REQA_AGENT_USER": " ", "REQA_AGENT_PASSWORD": ""})
    assert settings.model_key is None
    assert (settings.agent_db.user, settings.agent_db.password) == ("reqa_agent", None)


def test_keys_and_passwords_do_not_show_when_settings_are_printed() -> None:
    shown = repr(load_settings(FULL))
    for secret in (FAKE_DB_PASSWORD, FAKE_AGENT_PASSWORD, FAKE_KEY, FAKE_LAW_KEY, FAKE_MODEL_KEY):
        assert secret not in shown


def test_port_must_be_a_number() -> None:
    with pytest.raises(IngestError, match="POSTGRES_PORT"):
        load_settings({"POSTGRES_PORT": "five"})


class Asked(dict[str, str]):
    """load_settings가 찾은 이름을 적어 두는 사전."""

    def __init__(self) -> None:
        super().__init__()
        self.names: set[str] = set()

    def get(self, name: str, default: str | None = None) -> str | None:  # type: ignore[override]
        self.names.add(name)
        return super().get(name, default)


def test_example_file_has_the_names_the_code_reads() -> None:
    """.env.example은 .env를 만들 때 베끼는 파일이다. 이름이 코드와 어긋나면(옛 이름 ANTHROPIC_API_KEY처럼) 적은 값이 읽히지 않는다."""
    asked = Asked()
    load_settings(asked)
    example = dotenv_values(REPO / ".env.example", interpolate=False)
    assert set(example) == asked.names
    secrets = ("DATA_GO_KR_SERVICE_KEY", "LAW_GO_KR_OC", "POSTGRES_PASSWORD", "REQA_AGENT_PASSWORD", MODEL_KEY_ENV)
    assert [example[name] for name in secrets] == [""] * len(secrets)  # 저장소에는 값이 빈 예시만 둔다
