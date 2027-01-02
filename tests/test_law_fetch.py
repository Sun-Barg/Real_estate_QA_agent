"""법령 받기(law fetch) 시험: 목록 파일, 받을 줄 고르기, 저장본, 받은 것이 청한 것인지 확인하기, 멈추기.

법제처는 httpx.MockTransport로 흉내 낸다. 요청 간격과 상한, 오류 응답을 남기는 규칙은 tests/test_api.py와
tests/test_requester.py가 본다.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path

import httpx
import pytest
from fake_law import REFUSED, FakeLaw, FakeLawApi, body_page, list_page
from fakes import FAKE_KEY, FAKE_LAW_KEY, FakeTime

from real_estate_qa_agent.errors import (
    ApiError,
    ApiLimitError,
    CacheError,
    DataFormatError,
    IngestError,
    MissingKeyError,
)
from real_estate_qa_agent.law import __main__ as law_cli
from real_estate_qa_agent.law.catalog import pick, read_names
from real_estate_qa_agent.law.client import LawClient
from real_estate_qa_agent.law.parse import parse_list

HOUSE = FakeLaw("가짜주택법", "900001", "500001")
HOUSE_DECREE = FakeLaw("가짜주택법 시행령", "900002", "500002", kind="대통령령", effective="20250902")
HOUSE_RULE = FakeLaw("가짜주택법 시행규칙", "900003", "500003", kind="국토교통부령", effective="20250903")
OTHER_HOUSE = FakeLaw("다른 가짜주택법", "900004", "500004")  # 이름의 일부가 같아 목록에 함께 나온다
LEASE = FakeLaw("가짜 임대에 관한 법률", "900005", "500005")
LAWS = [OTHER_HOUSE, HOUSE_RULE, HOUSE, HOUSE_DECREE, LEASE]
NAMES = [HOUSE.name, LEASE.name]
RECEIVED_AT = datetime(2026, 1, 1, 15, 30, tzinfo=UTC)  # 한국 시각으로는 2026-01-02 00:30


@pytest.fixture
def connect(tmp_path: Path, fake_time: FakeTime) -> Callable[..., tuple[LawClient, FakeLawApi]]:
    def build(
        laws: list[FakeLaw] = LAWS, key: str | None = FAKE_LAW_KEY, answers: dict[str, httpx.Response] | None = None
    ) -> tuple[LawClient, FakeLawApi]:
        api = FakeLawApi(laws, fake_time, answers)
        client = LawClient(
            tmp_path / "law",
            key,
            transport=httpx.MockTransport(api),
            sleep=fake_time.sleep,
            clock=fake_time.clock,
            now=lambda: RECEIVED_AT,
        )
        return client, api

    return build


def saved_folders(root: Path) -> list[str]:
    return sorted(path.parent.relative_to(root).as_posix() for path in root.rglob("meta.json"))


def test_names_are_read_without_notes_and_blank_lines() -> None:
    assert read_names("# 설명\n\n  가짜주택법 \n# 묶음\n가짜 임대에 관한 법률\n") == NAMES
    assert "민법" in read_names()  # 저장소의 목록 파일도 같은 규칙으로 읽힌다


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("가짜법\n나머지법\n가짜법\n", "같은 이름이 두 번 있습니다: 가짜법$"),
        ("가짜법\n가짜법 시행령\n", "함께 받습니다: 가짜법 시행령$"),
        ("가짜법 시행규칙\n가짜법\n", "함께 받습니다: 가짜법 시행규칙$"),
    ],
)
def test_names_that_would_be_fetched_twice_are_refused(text: str, message: str) -> None:
    with pytest.raises(IngestError, match=message):
        read_names(text)


def test_fetch_finds_the_decree_and_the_rule_and_never_asks_again(connect, tmp_path: Path, fake_time: FakeTime) -> None:
    client, api = connect()
    laws = law_cli.run_fetch(client, NAMES)
    assert [law.name for law in laws] == [HOUSE.name, HOUSE_DECREE.name, HOUSE_RULE.name, LEASE.name]
    # 목록을 모두 읽은 뒤에 본문을 받는다.
    assert api.asked == [*NAMES, "500001", "500002", "500003", "500005"]
    assert fake_time.sleeps == pytest.approx([1.0] * 5)
    assert saved_folders(tmp_path / "law") == [
        "body/900001_500001_20250901",
        "body/900002_500002_20250902",
        "body/900003_500003_20250903",
        "body/900005_500005_20250901",
        "list/가짜 임대에 관한 법률",
        "list/가짜주택법",
    ]

    later, api_later = connect(key=None)  # 새 실행은 저장본만 쓴다. 인증키가 없어도 된다.
    assert law_cli.run_fetch(later, NAMES) == laws
    assert api_later.asked == []


def test_requests_ask_for_the_version_in_force(connect) -> None:
    client, api = connect()
    law_cli.run_fetch(client, [LEASE.name])
    listing, body = api.requests
    assert str(listing.url).startswith("https://www.law.go.kr/DRF/lawSearch.do?")
    assert dict(listing.url.params) == {
        "OC": FAKE_LAW_KEY,
        "target": "eflaw",
        "type": "XML",
        "nw": "3",
        "display": "100",
        "query": LEASE.name,
    }
    assert str(body.url).startswith("https://www.law.go.kr/DRF/lawService.do?")
    assert dict(body.url.params) == {
        "OC": FAKE_LAW_KEY,
        "target": "eflaw",
        "type": "XML",
        "MST": LEASE.mst,
        "efYd": LEASE.effective,
    }


def test_saved_list_has_no_key_and_says_what_was_asked(connect, tmp_path: Path) -> None:
    client, _ = connect()
    law_cli.run_fetch(client, [LEASE.name])
    folder = tmp_path / "law" / "list" / LEASE.name
    text = (folder / "response.xml").read_text(encoding="utf-8")
    assert "lawService.do?OC=***&amp;target=eflaw" in text and FAKE_LAW_KEY not in text
    meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
    assert meta["fetched_at"] == RECEIVED_AT.isoformat()
    assert meta["request"]["query"] == LEASE.name and "OC" not in meta["request"]


def test_only_the_changed_law_is_fetched_when_the_lists_are_read_again(connect, tmp_path: Path) -> None:
    client, _ = connect()
    law_cli.run_fetch(client, NAMES)
    (tmp_path / "law" / "list").rename(tmp_path / "old_list")
    amended = replace(LEASE, mst="500099", number="23456", promulgated="20251201", effective="20260101")
    later, api = connect([*LAWS[:-1], amended])
    assert law_cli.run_fetch(later, NAMES)[-1].mst == "500099"
    assert api.asked == [*NAMES, "500099"]


def listed(*laws: FakeLaw) -> tuple:
    return parse_list(list_page(laws))


def test_version_in_force_on_the_day_the_list_was_received_is_picked() -> None:
    """한 법령에 현행인 줄이 여럿이어도 그날까지 시행된 것 가운데 가장 늦은 것이다."""
    old = replace(LEASE, mst="1", effective="20250101")
    today = replace(LEASE, mst="2", effective="20260102")
    tomorrow = replace(LEASE, mst="3", effective="20260103")
    repealed = replace(LEASE, mst="4", effective="20260102", status="연혁")
    rows = listed(tomorrow, old, today, repealed)
    assert [law.mst for law in pick(rows, LEASE.name, date(2026, 1, 2))] == ["2"]
    assert [law.mst for law in pick(rows, LEASE.name, date(2026, 1, 1))] == ["1"]
    with pytest.raises(DataFormatError, match="시행일자가 같은 현행"):
        pick(listed(today, replace(today, mst="5")), LEASE.name, date(2026, 1, 2))


def test_day_of_the_list_is_the_day_in_korea(connect) -> None:
    """RECEIVED_AT은 세계 표준시로 1월 1일이고 한국 시각으로 1월 2일이다."""
    client, _ = connect([replace(LEASE, effective="20260102")])
    assert len(law_cli.run_fetch(client, [LEASE.name])) == 1


def test_names_not_found_are_all_told_before_any_body_is_asked_for(connect) -> None:
    """법률 없이 시행령만 나온 이름도 찾지 못한 것이다."""
    client, api = connect([*LAWS, FakeLaw("홀로 가짜법 시행령", "900006", "500006", kind="대통령령")])
    asked = ["주택법", LEASE.name, "없는 가짜법", "홀로 가짜법"]
    with pytest.raises(DataFormatError) as caught:
        law_cli.run_fetch(client, asked)
    message = str(caught.value)
    assert "「주택법」: 이름이 똑같은 현행 법령을 찾지 못했습니다. 찾은 것: 「다른 가짜주택법」" in message
    assert "「없는 가짜법」: 이름이 똑같은 현행 법령을 찾지 못했습니다. 찾은 것: 없음" in message
    assert "「홀로 가짜법」: 이름이 똑같은 현행 법령을 찾지 못했습니다. 찾은 것: 「홀로 가짜법 시행령」" in message
    assert LEASE.name not in message
    assert api.asked == asked


@pytest.mark.parametrize(
    ("answer", "error", "message"),
    [
        (httpx.Response(200, content=list_page(LAWS, total=101)), DataFormatError, "101건이라는데 응답에는 5건"),
        (httpx.Response(200, content=list_page([], code="99")), ApiError, r"\[99\]"),
        (httpx.Response(200, content=list_page([replace(LEASE, law_id="5")])), DataFormatError, "법령ID가 숫자 6자리"),
        (httpx.Response(200, content=list_page([replace(LEASE, effective="2025-9-1")])), DataFormatError, "시행일자"),
        (httpx.Response(200, content=list_page([replace(LEASE, effective="20250931")])), DataFormatError, "시행일자"),
        (httpx.Response(200, content=list_page([replace(LEASE, effective="202509011")])), DataFormatError, "시행일자"),
        (httpx.Response(200, content=list_page([replace(LEASE, name="")])), DataFormatError, "<법령명한글>가 없거나"),
        (httpx.Response(200, content=body_page(LEASE)), DataFormatError, "처음 보는 응답 모양입니다: <법령>"),
        (httpx.Response(200, content=b"<html><body>"), DataFormatError, "XML로 읽을 수 없는 응답"),
        (httpx.Response(200, content=REFUSED), ApiError, "LAW_GO_KR_OC와, .* 등록한 IP"),
        (httpx.Response(429, content=b"slow down"), ApiLimitError, "너무 많다"),
    ],
)
def test_unexpected_list_stops_and_is_not_saved(
    connect, tmp_path: Path, answer: httpx.Response, error: type[IngestError], message: str
) -> None:
    client, api = connect(answers={HOUSE.name: answer})
    with pytest.raises(error, match=message):
        law_cli.run_fetch(client, NAMES)
    assert len(api.asked) == 1  # 재시도하지 않고, 다음 것도 청하지 않는다
    assert saved_folders(tmp_path / "law") == []
    assert len(list((tmp_path / "law" / "_errors").iterdir())) == 1


@pytest.mark.parametrize(
    "other",
    [
        replace(LEASE, law_id="900009"),
        replace(LEASE, name="다른 가짜 법률"),
        replace(LEASE, promulgated="20250302"),
        replace(LEASE, number="12346"),
        replace(LEASE, effective="20250831"),
        replace(LEASE, articles=""),
    ],
)
def test_body_of_another_law_or_version_is_not_saved(connect, tmp_path: Path, other: FakeLaw) -> None:
    client, _ = connect(answers={LEASE.mst: httpx.Response(200, content=body_page(other))})
    with pytest.raises(DataFormatError, match="다른 판의 본문이 왔습니다|조문이 하나도 없습니다"):
        law_cli.run_fetch(client, [LEASE.name])
    assert saved_folders(tmp_path / "law") == [f"list/{LEASE.name}"]


def test_number_padded_with_zeros_is_the_same_number(connect) -> None:
    """공포번호의 앞에 0을 채워 적는 곳이 목록과 본문 가운데 한쪽뿐이어도 같은 판으로 본다. 그런 응답을 본 적은 없다."""
    rule = replace(LEASE, number="01234")
    client, _ = connect(
        [rule], answers={rule.mst: httpx.Response(200, content=body_page(replace(rule, number="1234")))}
    )
    assert len(law_cli.run_fetch(client, [rule.name])) == 1


def test_fetch_goes_on_from_where_it_stopped(connect) -> None:
    client, _ = connect(answers={HOUSE_DECREE.mst: httpx.Response(500, content=b"")})
    with pytest.raises(ApiError, match="HTTP 500"):
        law_cli.run_fetch(client, NAMES)
    later, api = connect()
    assert len(law_cli.run_fetch(later, NAMES)) == 4
    assert api.asked == ["500002", "500003", "500005"]


def test_broken_saved_copy_stops_the_fetch(connect, tmp_path: Path) -> None:
    client, _ = connect()
    law_cli.run_fetch(client, NAMES)
    body = tmp_path / "law" / "body" / "900002_500002_20250902"
    (body / "meta.json").unlink()
    later, api = connect()
    with pytest.raises(CacheError, match="body/900002_500002_20250902: .*meta.json이 없어"):
        law_cli.run_fetch(later, NAMES)
    (body / "meta.json").write_text("{}", encoding="utf-8")
    with pytest.raises(CacheError, match="저장본을 읽을 수 없습니다"):
        law_cli.run_fetch(later, NAMES)
    assert api.asked == []


def test_command_saves_under_raw_dir_and_needs_no_key_when_all_is_saved(
    connect, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    client, _ = connect()
    law_cli.run_fetch(client, NAMES)
    monkeypatch.setattr(law_cli, "read_names", lambda: NAMES)
    monkeypatch.setenv("RAW_DIR", str(tmp_path))
    monkeypatch.setenv("LAW_GO_KR_OC", "")
    assert law_cli.main(["fetch"]) == 0
    shown = capsys.readouterr().err
    assert "찾은 법령 4개(법률 2개, 대통령령 1개, 국토교통부령 1개) 가운데 본문을 새로 받을 것 0개" in shown
    assert "이번 실행에 보낸 요청: 0건" in shown


def test_command_reads_its_own_key_and_the_limit_of_requests(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    monkeypatch.setenv("RAW_DIR", str(tmp_path))
    monkeypatch.setenv("DATA_GO_KR_SERVICE_KEY", FAKE_KEY)  # 다른 API의 키로 법제처에 요청하지 않는다
    monkeypatch.setenv("LAW_GO_KR_OC", "")
    assert law_cli.main(["fetch"]) == 1
    assert "LAW_GO_KR_OC가 없습니다" in capsys.readouterr().err

    monkeypatch.setenv("LAW_GO_KR_OC", FAKE_LAW_KEY)
    assert law_cli.main(["fetch", "--max-requests", "0"]) == 1
    assert "요청 0건을 다 썼습니다" in capsys.readouterr().err


def test_command_says_how_to_go_on_after_a_limit_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    def limited(*args: object) -> None:
        raise ApiLimitError("HTTP 429", "너무 많음")

    monkeypatch.setenv("RAW_DIR", str(tmp_path))
    monkeypatch.setattr(law_cli, "run_fetch", limited)
    assert law_cli.main(["fetch"]) == 1
    assert "한도가 풀린 뒤 같은 명령을 다시 실행하면 이어서 받습니다" in capsys.readouterr().err


def test_missing_key_is_told_before_any_request(connect) -> None:
    client, api = connect(key=None)
    with pytest.raises(MissingKeyError, match="LAW_GO_KR_OC"):
        law_cli.run_fetch(client, NAMES)
    assert api.asked == []
