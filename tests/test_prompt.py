"""시스템 프롬프트 글 시험: 판마다의 파일과 본문 해시, 판 고르기, 적힌 범위, 적힌 열이 DB와 같은지."""

from __future__ import annotations

import re
from importlib.resources import files
from pathlib import Path

import psycopg
import pytest
from conftest import AgentDb

from real_estate_qa_agent import scope
from real_estate_qa_agent.prompt import (
    PROMPTS_DIR,
    PromptFormatError,
    PromptVersionError,
    SystemPrompt,
    available_versions,
    documented_columns,
    load_prompt,
    parse_prompt,
    prompt_file,
    read_version,
    versions_in,
)
from real_estate_qa_agent.role import AGENT_RELATIONS
from real_estate_qa_agent.sqltool import SqlLimits, SqlTool

# 판 번호마다 본문의 SHA-256. 실행 기록은 판 번호로 "어느 글을 보냈는지"를 가리므로 둘이 어긋나면 안 된다.
# 본문을 고칠 때는 가장 새 판의 파일을 다음 번호의 이름으로 복사해 고치고(prompts/system_prompt_v<판>.md, 첫 줄의
# 판 번호도 함께) 여기에 새 줄을 더한다. 옛 줄과 옛 파일은 지우지 않는다.
# 아직 어떤 실행 기록에도 쓰이지 않은 판이면 그 파일을 고치고 그 판의 해시만 고쳐도 된다.
# 판 1 ~ 3의 값은 v0.2에서 적은 그대로다. 그때는 파일이 하나였고(system_prompt.md), v0.3에서 판마다 파일로 나눴다.
KNOWN_VERSIONS = {
    1: "694e39fde8546b2cc7ad0ee6168ed29ac3880b8bf2e3c5ce096688947c5ae049",
    2: "db2f6fb1739dfbbf12be265f74244ba150410c6150e6fa7992732afc8dde1b95",
    3: "72e7e9643b1068c246a5f555395f0faf6072d3d98a6c51a48ad2bfcd16731f7c",
    4: "7f474dbfa454c896a922a9487a84a388c279e35a670ca75e73ea50c7028c3ff1",
}
# 있는 판은 모두 골라 돌릴 수 있으므로(evaluate run --prompt-version), 판마다 지금의 DB와 범위를 설명하는지 본다.
each_version = pytest.mark.parametrize("version", sorted(KNOWN_VERSIONS))


def test_every_version_is_kept_with_the_hash_recorded_for_it() -> None:
    """판마다 파일이 있고 본문이 적어 둔 해시와 같다. 옛 판의 글이 바뀌면 그 판으로 낸 숫자와 견줄 수 없다."""
    assert available_versions() == tuple(sorted(KNOWN_VERSIONS))
    for version, sha256 in KNOWN_VERSIONS.items():
        prompt = load_prompt(version)
        assert prompt.version == version
        assert prompt.sha256 == sha256, (
            f"{prompt_file(version)}의 본문이 바뀌었습니다. 있는 판은 고치지 않습니다. "
            "다음 번호의 파일을 새로 만들고 KNOWN_VERSIONS에 그 해시를 적으세요."
        )


def test_newest_version_is_read_when_none_is_chosen() -> None:
    newest = max(KNOWN_VERSIONS)
    assert load_prompt() == load_prompt(newest) and load_prompt().version == newest
    assert len({load_prompt(version).body for version in KNOWN_VERSIONS}) == len(KNOWN_VERSIONS)  # 판마다 글이 다르다


def test_prompts_folder_holds_nothing_but_the_versions() -> None:
    """이름이 정한 모양이 아닌 파일은 판으로 세지 않는다. 이름을 잘못 적은 판이 조용히 빠지지 않게 여기서 본다."""
    names = sorted(entry.name for entry in files("real_estate_qa_agent").joinpath(PROMPTS_DIR).iterdir())
    assert names == sorted(prompt_file(version) for version in KNOWN_VERSIONS)


def test_version_that_is_not_kept_is_refused() -> None:
    kept = ", ".join(str(version) for version in sorted(KNOWN_VERSIONS))
    with pytest.raises(PromptVersionError, match=f"판 99의 글이 없습니다. 있는 판: {kept}$"):
        load_prompt(99)


def write_version(folder: Path, name: str, header: int) -> None:
    (folder / name).write_text(f"프롬프트 판: {header}\n---\n본문 {header}\n", encoding="utf-8")


def test_versions_are_found_by_file_name_and_sorted_as_numbers(tmp_path: Path) -> None:
    for number in (9, 10, 2):
        write_version(tmp_path, prompt_file(number), number)
    others = (
        "system_prompt_v03.md",  # 번호 하나에 이름이 둘이 되지 않게 앞의 0은 받지 않는다
        "system_prompt_v0.md",
        "system_prompt_v4_draft.md",
        "system_prompt_v7.md.bak",
        "old_system_prompt_v8.md",
        "system_prompt.md",
        "v5.md",
    )
    for other in others:
        write_version(tmp_path, other, 1)
    assert versions_in(tmp_path) == (2, 9, 10)
    assert read_version(tmp_path, 10) == SystemPrompt(version=10, body="본문 10")
    with pytest.raises(PromptVersionError, match="판 3의 글이 없습니다. 있는 판: 2, 9, 10"):
        read_version(tmp_path, 3)
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(PromptVersionError, match="판 1의 글이 없습니다. 있는 판: 없음"):
        read_version(empty, 1)


def test_number_in_the_file_must_be_the_number_in_its_name(tmp_path: Path) -> None:
    """옛 판의 파일을 복사하고 첫 줄을 고치지 않으면, 새 판의 기록에 옛 판 번호가 적힌다."""
    write_version(tmp_path, prompt_file(4), 3)
    with pytest.raises(PromptFormatError, match="^system_prompt_v4.md의 첫 줄에 적힌 판 번호가 3입니다"):
        read_version(tmp_path, 4)


@each_version
def test_header_is_not_sent_to_the_model(version: int) -> None:
    prompt = load_prompt(version)
    assert "프롬프트 판" not in prompt.body
    assert prompt.body.startswith("# 역할")
    assert prompt.body == prompt.body.strip()


@each_version
def test_windows_line_endings_give_the_same_body(version: int) -> None:
    text = files("real_estate_qa_agent").joinpath(PROMPTS_DIR, prompt_file(version)).read_text(encoding="utf-8")
    assert parse_prompt(text.replace("\n", "\r\n")) == parse_prompt(text) == load_prompt(version)


@pytest.mark.parametrize(
    "text",
    ["", "# 역할\n본문", "프롬프트 판: 1\n본문", "프롬프트 판: 일\n---\n본문", "프롬프트 판: 1\n---\n   \n"],
)
def test_bad_header_is_refused(text: str) -> None:
    # 어느 파일이 틀렸는지 오류 글의 머리에 적힌다.
    with pytest.raises(PromptFormatError, match="^가짜 파일(의 첫 줄은|에 본문이) "):
        parse_prompt(text, "가짜 파일")


def test_version_and_body_are_parsed() -> None:
    assert parse_prompt("프롬프트 판: 12\n---\n\n본문 한 줄\n") == SystemPrompt(version=12, body="본문 한 줄")


@each_version
def test_scope_in_the_prompt_is_the_scope_the_footer_states(version: int) -> None:
    body = load_prompt(version).body
    for value in (
        scope.DATA_SOURCE,
        scope.REGION_LABEL,
        f"{scope.FIRST_MONTH} ~ {scope.LAST_MONTH}",
        scope.FETCHED_ON,
    ):
        assert value in body


@each_version
def test_documented_relations_are_the_ones_the_role_can_read(version: int) -> None:
    body = load_prompt(version).body
    headings = re.findall(r"^## (.+)$", body, flags=re.MULTILINE)
    assert headings == list(AGENT_RELATIONS)


@each_version
def test_prompt_does_not_restate_the_tool_limits(version: int) -> None:
    """제한값은 도구 설명이 SqlLimits에서 만들어 적는다. 프롬프트에 같은 수를 또 적으면 어긋날 수 있다."""
    body = load_prompt(version).body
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


@each_version
def test_documented_columns_are_the_columns_in_the_database(agent_db: AgentDb, version: int) -> None:
    """프롬프트가 설명하는 열과 형이 DB와 같다. 열을 더하거나 이름을 바꾸면 프롬프트도 고쳐야 한다.

    옛 판은 고칠 수 없으므로, 그때는 옛 판을 그 DB로 돌려 새 판과 견줄 수 없다는 뜻이다.
    """
    documented = documented_columns(load_prompt(version).body)
    assert set(documented) == {"apt_trade", "region"}
    for relation, columns in documented.items():
        assert columns == column_types(agent_db.owner, relation), relation
    # 뷰는 "열은 apt_trade와 같다"고만 적었다.
    assert column_types(agent_db.owner, "apt_trade_not_cancelled") == column_types(agent_db.owner, "apt_trade")


@each_version
def test_example_sql_in_the_prompt_runs_as_the_agent(agent_db: AgentDb, version: int) -> None:
    blocks = re.findall(r"```sql\n(.+?)```", load_prompt(version).body, flags=re.DOTALL)
    assert blocks
    tool = SqlTool(agent_db.agent)
    for block in blocks:
        result = tool.run(block)
        assert result.ok, result.error


# 프롬프트가 예로 든 SQL 조각과, 그것을 끼워 실행해 볼 쿼리. 조각은 가장 새 판에 적힌 글자 그대로다
# (판마다 예가 달라 옛 판에는 없는 것이 있다).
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
