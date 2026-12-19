"""명령 단위 시험: 기간과 지역 고르기, 받기에서 넣기까지 한 번에.

main()은 .env의 실제 설정을 읽으므로 여기서 부르지 않는다. run_fetch와 run_load를 직접 부른다.
"""

from __future__ import annotations

from datetime import UTC, datetime

import httpx
import psycopg
import pytest
from fakes import FAKE_KEY, FakeTime, make_item, make_page

from real_estate_qa_agent import db
from real_estate_qa_agent.api import RtmsClient
from real_estate_qa_agent.cache import RawCache, UnitKey
from real_estate_qa_agent.config import load_settings
from real_estate_qa_agent.errors import ApiLimitError, IngestError, LoaderBusyError
from real_estate_qa_agent.ingest import build_units, month_range, run_fetch, run_load, select_regions
from real_estate_qa_agent.regions import SEOUL_GU

FETCHED_AT = datetime(2026, 12, 19, 12, 0, tzinfo=UTC)


def test_month_range() -> None:
    assert month_range("2019-11", "2020-02") == ["201911", "201912", "202001", "202002"]
    assert month_range("2024-07", "2024-07") == ["202407"]
    assert len(month_range("2020-01", "2026-10")) == 82  # 결정 1의 기간


@pytest.mark.parametrize("start,end", [("2020-1", "2020-02"), ("2020-13", "2021-01"), ("2021-01", "2020-12")])
def test_bad_month_range(start: str, end: str) -> None:
    with pytest.raises(IngestError):
        month_range(start, end)


def test_select_regions() -> None:
    assert len(select_regions(None)) == 25
    assert [r.lawd_cd for r in select_regions(["11680", "11110", "11680"])] == ["11680", "11110"]
    with pytest.raises(IngestError, match="99999"):
        select_regions(["99999"])


def test_units_go_month_by_month() -> None:
    units = build_units(["202001", "202002"], select_regions(["11110", "11140"]))
    assert units == [
        UnitKey("11110", "202001"),
        UnitKey("11140", "202001"),
        UnitKey("11110", "202002"),
        UnitKey("11140", "202002"),
    ]
    assert len(build_units(month_range("2020-01", "2026-10"), SEOUL_GU)) == 2050


def api_for(units_items: dict[tuple[str, str], int], fake_time: FakeTime) -> httpx.MockTransport:
    """요청한 지역코드와 계약월에 맞는 가짜 응답을 만든다."""

    def handle(request: httpx.Request) -> httpx.Response:
        lawd, ym = request.url.params["LAWD_CD"], request.url.params["DEAL_YMD"]
        n = units_items[(lawd, ym)]
        items = [
            make_item(sggCd=lawd, dealYear=ym[:4], dealMonth=str(int(ym[4:])), aptSeq=f"{lawd}-{i:04d}")
            for i in range(n)
        ]
        fake_time.now += 0.1
        return httpx.Response(200, content=make_page(items))

    return httpx.MockTransport(handle)


def test_fetch_then_load(tmp_path, fake_time: FakeTime, db_conn: psycopg.Connection) -> None:
    counts = {("11110", "202407"): 3, ("11680", "202407"): 0, ("11110", "202408"): 2, ("11680", "202408"): 5}
    units = build_units(["202407", "202408"], select_regions(["11110", "11680"]))
    cache = RawCache(tmp_path / "raw")

    with RtmsClient(
        cache, FAKE_KEY, transport=api_for(counts, fake_time), sleep=fake_time.sleep, clock=fake_time.clock
    ) as client:
        fetched = run_fetch(client, units)
        assert (fetched.fetched, fetched.items, client.requests_sent) == (4, 10, 4)
        again = run_fetch(client, units)
        assert (again.fetched, again.from_cache, client.requests_sent) == (0, 4, 4)

    summary = run_load(db_conn, cache, units)
    assert (summary.loaded, summary.rows, summary.failed, summary.missing) == (4, 10, [], [])
    assert summary.empty == [UnitKey("11680", "202407")]

    run_load(db_conn, cache, units)  # 두 번 넣어도 같다
    assert db_conn.execute("SELECT count(*) FROM apt_trade").fetchone()[0] == 10


def test_load_reports_bad_units_and_keeps_going(tmp_path, db_conn: psycopg.Connection) -> None:
    cache = RawCache(tmp_path / "raw")
    good, bad = UnitKey("11110", "202407"), UnitKey("11140", "202407")
    cache.write(good, [make_page([make_item()])], total_count=1, rows_per_page=1000, fetched_at=FETCHED_AT)
    # sggCd가 요청한 지역코드(11140)와 다른 원본
    cache.write(bad, [make_page([make_item(sggCd="11110")])], total_count=1, rows_per_page=1000, fetched_at=FETCHED_AT)

    summary = run_load(db_conn, cache, [good, bad, UnitKey("11170", "202407")])
    assert summary.loaded == 1
    assert [key for key, _ in summary.failed] == [bad]
    assert "sggCd" in summary.failed[0][1]
    assert summary.missing == [UnitKey("11170", "202407")]
    assert db_conn.execute("SELECT count(*) FROM apt_trade").fetchone()[0] == 1


def test_load_reports_unknown_tags(tmp_path, db_conn: psycopg.Connection) -> None:
    cache = RawCache(tmp_path / "raw")
    key = UnitKey("11110", "202407")
    cache.write(key, [make_page([make_item(newField="x")])], total_count=1, rows_per_page=1000, fetched_at=FETCHED_AT)
    assert run_load(db_conn, cache, [key]).unknown_tags == {"newField"}


def test_load_refuses_while_another_load_runs(tmp_path, db_conn: psycopg.Connection) -> None:
    other = psycopg.connect(**load_settings().db.connect_kwargs(), autocommit=True)
    try:
        with db.loader_lock(other):
            with pytest.raises(LoaderBusyError):
                run_load(db_conn, RawCache(tmp_path), [UnitKey("11110", "202407")])
    finally:
        other.close()


def test_fetch_stops_at_limit_and_resumes(tmp_path, fake_time: FakeTime) -> None:
    cache = RawCache(tmp_path / "raw")
    units = build_units(["202407", "202408", "202409"], select_regions(["11110"]))
    responses = [
        httpx.Response(200, content=make_page([make_item()])),
        httpx.Response(200, content=make_page([], result_code="22", result_msg="LIMITED")),
    ]
    sent: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        sent.append(request.url.params["DEAL_YMD"])
        return responses.pop(0)

    with RtmsClient(
        cache, FAKE_KEY, transport=httpx.MockTransport(handle), sleep=fake_time.sleep, clock=fake_time.clock
    ) as client:
        with pytest.raises(ApiLimitError):
            run_fetch(client, units)
    assert sent == ["202407", "202408"]
    assert cache.has(units[0]) and not cache.has(units[1])

    # 다음 날: 받은 단위는 건너뛰고 멈춘 곳부터 받는다
    responses[:] = [httpx.Response(200, content=make_page([make_item()])) for _ in range(2)]
    sent.clear()
    with RtmsClient(
        cache, FAKE_KEY, transport=httpx.MockTransport(handle), sleep=fake_time.sleep, clock=fake_time.clock
    ) as client:
        summary = run_fetch(client, units)
    assert sent == ["202408", "202409"]
    assert (summary.fetched, summary.from_cache) == (2, 1)
