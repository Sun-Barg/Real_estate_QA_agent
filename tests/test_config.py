"""설정 읽기 시험. 실제 .env와 환경 변수를 읽지 않게 값을 직접 넘긴다."""

from __future__ import annotations

from pathlib import Path

import pytest
from fakes import FAKE_AGENT_PASSWORD, FAKE_DB_PASSWORD, FAKE_KEY, FAKE_MODEL_KEY

from real_estate_qa_agent.config import load_settings
from real_estate_qa_agent.errors import IngestError

FULL = {
    "POSTGRES_HOST": "db.example.invalid",
    "POSTGRES_PORT": "6543",
    "POSTGRES_DB": "other",
    "POSTGRES_USER": "loader",
    "POSTGRES_PASSWORD": FAKE_DB_PASSWORD,
    "REQA_AGENT_USER": "reader",
    "REQA_AGENT_PASSWORD": FAKE_AGENT_PASSWORD,
    "DATA_GO_KR_SERVICE_KEY": FAKE_KEY,
    "ANTHROPIC_API_KEY": FAKE_MODEL_KEY,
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
    assert settings.raw_dir == Path("data/raw")
    # 키와 비밀번호는 없어도 읽기는 된다. 필요한 명령이 쓸 때 멈춘다.
    assert (settings.service_key, settings.model_key, settings.db.password, settings.agent_db.password) == (
        None,
        None,
        None,
        None,
    )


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
    assert (settings.service_key, settings.model_key) == (FAKE_KEY, FAKE_MODEL_KEY)
    assert settings.raw_dir == Path("somewhere/raw")


def test_missing_password_names_the_variable_to_fill_in() -> None:
    settings = load_settings({})
    with pytest.raises(IngestError, match="POSTGRES_PASSWORD가 없습니다"):
        settings.db.connect_kwargs()
    with pytest.raises(IngestError, match="REQA_AGENT_PASSWORD가 없습니다"):
        settings.agent_db.connect_kwargs()


def test_blank_values_count_as_missing() -> None:
    settings = load_settings({"ANTHROPIC_API_KEY": "  ", "REQA_AGENT_USER": " ", "REQA_AGENT_PASSWORD": ""})
    assert settings.model_key is None
    assert (settings.agent_db.user, settings.agent_db.password) == ("reqa_agent", None)


def test_keys_and_passwords_do_not_show_when_settings_are_printed() -> None:
    shown = repr(load_settings(FULL))
    for secret in (FAKE_DB_PASSWORD, FAKE_AGENT_PASSWORD, FAKE_KEY, FAKE_MODEL_KEY):
        assert secret not in shown


def test_port_must_be_a_number() -> None:
    with pytest.raises(IngestError, match="POSTGRES_PORT"):
        load_settings({"POSTGRES_PORT": "five"})
