"""시스템 프롬프트 글 시험: 판 번호와 본문 해시, 적힌 범위, 적힌 열이 DB와 같은지."""

from __future__ import annotations

import re
from importlib.resources import files

import psycopg
import pytest
from conftest import AgentDb

from real_estate_qa_agent import scope
from real_estate_qa_agent.prompt import (
    PROMPT_FILE,
    PromptFormatError,
    SystemPrompt,
    documented_columns,
    load_prompt,
    parse_prompt,
)
from real_estate_qa_agent.role import AGENT_RELATIONS
from real_estate_qa_agent.sqltool import SqlLimits, SqlTool

# 판 번호마다 본문의 SHA-256. 실행 기록은 판 번호로 "어느 글을 보냈는지"를 가리므로 둘이 어긋나면 안 된다.
# 본문을 고쳤으면 system_prompt.md의 판 번호를 올리고 여기에 새 줄을 더한다. 옛 줄은 지우지 않는다.
# 아직 어떤 실행 기록에도 쓰이지 않은 판이면(v0.2의 문항과 조건을 굳히기 전) 그 판의 해시만 고쳐도 된다.
KNOWN_VERSIONS = {
    1: "694e39fde8546b2cc7ad0ee6168ed29ac3880b8bf2e3c5ce096688947c5ae049",
    2: "db2f6fb1739dfbbf12be265f74244ba150410c6150e6fa7992732afc8dde1b95",
    3: "72e7e9643b1068c246a5f555395f0faf6072d3d98a6c51a48ad2bfcd16731f7c",
}


def test_body_matches_the_hash_recorded_for_its_version() -> None:
    prompt = load_prompt()
    assert prompt.version == max(KNOWN_VERSIONS)
    assert prompt.sha256 == KNOWN_VERSIONS[prompt.version], (
        "system_prompt.md의 본문이 바뀌었습니다. 판 번호를 올리고 KNOWN_VERSIONS에 새 해시를 적으세요."
    )


def test_header_is_not_sent_to_the_model() -> None:
    prompt = load_prompt()
    assert "프롬프트 판" not in prompt.body
    assert prompt.body.startswith("# 역할")
    assert prompt.body == prompt.body.strip()


def test_windows_line_endings_give_the_same_body() -> None:
    text = files("real_estate_qa_agent").joinpath(PROMPT_FILE).read_text(encoding="utf-8")
    assert parse_prompt(text.replace("\n", "\r\n")) == parse_prompt(text)


@pytest.mark.parametrize(
    "text",
    ["", "# 역할\n본문", "프롬프트 판: 1\n본문", "프롬프트 판: 일\n---\n본문", "프롬프트 판: 1\n---\n   \n"],
)
def test_bad_header_is_refused(text: str) -> None:
    with pytest.raises(PromptFormatError):
        parse_prompt(text)


def test_version_and_body_are_parsed() -> None:
    assert parse_prompt("프롬프트 판: 12\n---\n\n본문 한 줄\n") == SystemPrompt(version=12, body="본문 한 줄")


def test_scope_in_the_prompt_is_the_scope_the_footer_states() -> None:
    body = load_prompt().body
    for value in (
        scope.DATA_SOURCE,
        scope.REGION_LABEL,
        f"{scope.FIRST_MONTH} ~ {scope.LAST_MONTH}",
        scope.FETCHED_ON,
    ):
        assert value in body


def test_documented_relations_are_the_ones_the_role_can_read() -> None:
    body = load_prompt().body
    headings = re.findall(r"^## (.+)$", body, flags=re.MULTILINE)
    assert headings == list(AGENT_RELATIONS)


def test_prompt_does_not_restate_the_tool_limits() -> None:
    """제한값은 도구 설명이 SqlLimits에서 만들어 적는다. 프롬프트에 같은 수를 또 적으면 어긋날 수 있다."""
    body = load_prompt().body
    limits = SqlLimits()
    for phrase in (f"{limits.max_rows}행", f"{limits.max_calls}번", f"{limits.statement_timeout_ms // 1000}초"):
        assert phrase not in body


def column_types(conn: psycopg.Connection, relation: str) -> dict[str, str]:
    rows = conn.execute(
        "SELECT column_name, data_type FROM information_schema.columns "
        "WHERE table_schema = current_schema() AND table_name = %s ORDER BY ordinal_position",
        (relation,),
    ).fetchall()
    return dict(rows)


def test_documented_columns_are_the_columns_in_the_database(agent_db: AgentDb) -> None:
    """프롬프트가 설명하는 열과 형이 DB와 같다. 열을 더하거나 이름을 바꾸면 프롬프트도 고쳐야 한다."""
    documented = documented_columns(load_prompt().body)
    assert set(documented) == {"apt_trade", "region"}
    for relation, columns in documented.items():
        assert columns == column_types(agent_db.owner, relation), relation
    # 뷰는 "열은 apt_trade와 같다"고만 적었다.
    assert column_types(agent_db.owner, "apt_trade_not_cancelled") == column_types(agent_db.owner, "apt_trade")


def test_example_sql_in_the_prompt_runs_as_the_agent(agent_db: AgentDb) -> None:
    blocks = re.findall(r"```sql\n(.+?)```", load_prompt().body, flags=re.DOTALL)
    assert blocks
    tool = SqlTool(agent_db.agent)
    for block in blocks:
        result = tool.run(block)
        assert result.ok, result.error


# 프롬프트가 예로 든 SQL 조각과, 그것을 끼워 실행해 볼 쿼리. 조각은 프롬프트에 적힌 글자 그대로다.
SNIPPETS = [
    ("round(avg(deal_amount_manwon))", "SELECT {} FROM apt_trade_not_cancelled"),
    ("percentile_cont(0.5) WITHIN GROUP (ORDER BY deal_amount_manwon)", "SELECT {} FROM apt_trade_not_cancelled"),
    ("round(100.0 * a / NULLIF(b, 0), 1)", "SELECT {} FROM (SELECT 1 AS a, 0 AS b) AS v"),  # 0으로 나눠도 오류가 아니다
    ("deal_date >= DATE '2024-07-01' AND deal_date < DATE '2024-08-01'", "SELECT count(*) FROM apt_trade WHERE {}"),
    ("exclu_use_ar >= 84 AND exclu_use_ar < 85", "SELECT count(*) FROM apt_trade WHERE {}"),
    ("apt_nm LIKE '%은마%'", "SELECT count(*) FROM apt_trade WHERE {}"),
    ("estate_agent_sgg_nm LIKE '%서울 강남구%'", "SELECT count(*) FROM apt_trade WHERE {}"),
    ('AS "평균 거래금액(만원)"', "SELECT 1 {}"),
]


@pytest.mark.parametrize(("snippet", "query"), SNIPPETS)
def test_sql_snippets_in_the_prompt_are_valid(agent_db: AgentDb, snippet: str, query: str) -> None:
    assert f"`{snippet}`" in load_prompt().body
    result = SqlTool(agent_db.agent).run(query.format(snippet))
    assert result.ok, result.error
