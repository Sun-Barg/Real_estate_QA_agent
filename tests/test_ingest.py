"""명령 단위 시험: 기간과 지역 고르기, 받기에서 넣기까지 한 번에, 넣지 못한 단위 모으기, 종료 코드.

대부분은 run_fetch와 run_load를 직접 부른다. 종료 코드와 화면의 글을 보는 시험만 main()을 부르고, 그때 저장본 폴더와 DB의
스키마는 임시 것으로 바꾼다(load_env).
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, datetime

import httpx
import psycopg
import pytest
from fakes import FAKE_KEY, FakeTime, gateway_error, items_for, make_item, make_page

from real_estate_qa_agent import db, ingest, scope
from real_estate_qa_agent.api import RtmsClient
from real_estate_qa_agent.cache import CachedUnit, RawCache, UnitKey
from real_estate_qa_agent.config import load_settings
from real_estate_qa_agent.errors import ApiLimitError, CacheError, IngestError, LoaderBusyError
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


def test_defaults_are_the_scope_and_a_budget_below_the_daily_limit() -> None:
    """적지 않으면 답하는 범위 전체이고, 요청 수 상한은 README에 적은 9,000건이다(기술문서의 하루 한도는 10,000건)."""
    args = ingest._parser().parse_args(["fetch"])
    assert (args.start, args.end, args.region) == (scope.FIRST_MONTH, scope.LAST_MONTH, None)
    assert args.max_requests == 9_000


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


# ---- 한 단위만의 문제는 모아 두고 나머지를 넣는다

BEFORE, BAD, AFTER = (UnitKey("11110", month) for month in ("202406", "202407", "202408"))


def save(cache: RawCache, key: UnitKey, items: list[dict[str, str | None]], total_count: int | None = None) -> None:
    total = len(items) if total_count is None else total_count
    cache.write(key, [make_page(items)], total_count=total, rows_per_page=1000, fetched_at=FETCHED_AT)


def break_meta(cache: RawCache) -> None:
    save(cache, BAD, items_for(BAD, 2))
    (cache.unit_dir(BAD) / "meta.json").write_text('{"lawd_cd": "111', encoding="utf-8")


def lose_meta(cache: RawCache) -> None:
    save(cache, BAD, items_for(BAD, 2))
    (cache.unit_dir(BAD) / "meta.json").unlink()


def break_page(cache: RawCache) -> None:
    save(cache, BAD, items_for(BAD, 2))
    (cache.unit_dir(BAD) / "page_001.xml").write_bytes(b"<response><header>")


def replace_page_with_an_error_answer(cache: RawCache) -> None:
    save(cache, BAD, items_for(BAD, 2))
    (cache.unit_dir(BAD) / "page_001.xml").write_bytes(gateway_error("22", "LIMITED"))


@pytest.mark.parametrize(
    ("spoil", "reason"),
    [
        (break_meta, "저장본을 읽지 못했습니다"),
        (lose_meta, "meta.json이 없어"),  # '저장본 없음'이 아니다. fetch를 돌려도 이 폴더를 지워야 받는다
        (break_page, "1쪽: 저장본이 정상 응답이 아닙니다: XML로 읽을 수 없는"),
        (replace_page_with_an_error_answer, "1쪽: 저장본이 정상 응답이 아닙니다: [22]"),
        (lambda cache: save(cache, BAD, items_for(BAD, 2), total_count=3), "항목 수 2가 전체 건수 3와 다릅니다"),
        # 숫자이지만 열(smallint)의 범위를 넘는 값. 검수가 v0.3에서 load를 통째로 멈추게 한 값이다
        (
            lambda cache: save(cache, BAD, items_for(BAD, 2, buildYear="99999")),
            "DB가 받지 않는 값이 있습니다: smallint",
        ),
    ],
)
def test_one_bad_unit_does_not_stop_the_others(
    tmp_path, db_conn: psycopg.Connection, spoil: Callable[[RawCache], None], reason: str
) -> None:
    cache = RawCache(tmp_path / "raw")
    spoil(cache)
    for key, n in ((BEFORE, 1), (AFTER, 3)):
        save(cache, key, items_for(key, n))

    summary = run_load(db_conn, cache, [BEFORE, BAD, AFTER])
    assert (summary.loaded, summary.rows, summary.missing) == (2, 4, [])
    ((key, text),) = summary.failed
    assert key == BAD
    assert text.startswith("11110/202407") and reason in text
    months = db_conn.execute("SELECT deal_ym, count(*) FROM apt_trade GROUP BY 1 ORDER BY 1").fetchall()
    assert months == [("202406", 1), ("202408", 3)]


def test_unit_the_database_refuses_keeps_its_old_rows(tmp_path, db_conn: psycopg.Connection) -> None:
    old, new = RawCache(tmp_path / "old"), RawCache(tmp_path / "new")
    save(old, BAD, items_for(BAD, 2))
    run_load(db_conn, old, [BAD])
    save(new, BAD, [*items_for(BAD, 4), make_item(buildYear="99999")])
    assert [key for key, _ in run_load(db_conn, new, [BAD]).failed] == [BAD]
    assert db_conn.execute("SELECT count(*) FROM apt_trade").fetchone()[0] == 2
    assert db_conn.execute("SELECT count(*) FROM load_log").fetchone()[0] == 1


def test_broken_constraint_is_reported_without_the_row(tmp_path, db_conn: psycopg.Connection) -> None:
    """제약에 걸린 오류의 글에는 걸린 행이나 값이 딸려 온다(DETAIL). 알림에는 무엇에 걸렸는지만 적는다."""
    cache = RawCache(tmp_path / "raw")
    outside = UnitKey("99999", "202407")  # region 표에 없는 지역코드
    for key in (outside, AFTER):
        save(cache, key, items_for(key, 1))
    summary = run_load(db_conn, cache, [outside, AFTER])
    assert summary.loaded == 1
    ((key, text),) = summary.failed
    assert key == outside
    assert "foreign key constraint" in text
    assert "DETAIL" not in text and "\n" not in text


def test_lost_connection_stops_the_load(tmp_path, db_conn: psycopg.Connection, monkeypatch) -> None:
    """다음 단위에서도 날 오류는 단위의 실패로 모으지 않는다. 모으면 2,050개가 모두 '넣지 못함'이 된다."""
    cache = RawCache(tmp_path / "raw")
    for key in (BEFORE, AFTER):
        save(cache, key, items_for(key, 1))
    tried: list[str] = []

    def lost(_conn: object, unit: CachedUnit, _trades: object) -> int:
        tried.append(unit.meta.deal_ym)
        raise psycopg.OperationalError("server closed the connection unexpectedly")

    monkeypatch.setattr(db, "replace_unit", lost)
    with pytest.raises(psycopg.OperationalError):
        run_load(db_conn, cache, [BEFORE, AFTER])
    assert tried == [BEFORE.deal_ym]


# ---- load의 종료 코드와 끝의 알림


@pytest.fixture
def load_env(db_conn: psycopg.Connection, tmp_path, monkeypatch: pytest.MonkeyPatch) -> RawCache:
    """main()이 임시 스키마와 임시 저장본 폴더를 쓰게 한다. DB의 주소와 비밀번호는 실제 설정을 따른다."""
    schema = db_conn.execute("SELECT current_schema()").fetchone()[0]
    monkeypatch.setenv("PGOPTIONS", f"-c search_path={schema}")
    monkeypatch.setenv("RAW_DIR", str(tmp_path / "raw"))
    with db.connect(load_settings().db) as conn:  # 실제 자료가 든 표에 가짜 행을 넣지 않게, 부르기 전에 확인한다
        assert conn.execute("SELECT current_schema()").fetchone()[0] == schema
    return RawCache(tmp_path / "raw")


TWO_MONTHS = ["--from", "2024-07", "--to", "2024-08", "--region", "11110"]


def test_load_without_any_saved_unit_fails(load_env: RawCache, capsys) -> None:
    """v0.3까지는 아무것도 넣지 않고 0으로 끝났다. 폴더를 잘못 가리켰을 때 그렇게 된다."""
    assert ingest.main(["load", *TWO_MONTHS]) == 1
    shown = capsys.readouterr().err
    assert "넣기 끝: 단위 0개, 행 0개. 넣지 못한 단위 0개, 저장본 없는 단위 2개" in shown
    assert "ERROR 저장본이 하나도 없어 넣은 것이 없습니다" in shown
    assert f"저장본을 찾은 폴더: {load_env.root.as_posix()}" in shown


def test_load_of_a_partly_fetched_range_succeeds_with_a_warning(load_env: RawCache, capsys) -> None:
    """한도에 걸려 받다가 멈춘 데까지 넣어 보는 것은 실패가 아니다."""
    save(load_env, BAD, items_for(BAD, 2))
    assert ingest.main(["load", *TWO_MONTHS]) == 0
    shown = capsys.readouterr().err
    assert "WARNING 저장본이 없어 건너뜀(먼저 fetch): 11110/202408" in shown
    assert "받은 날" not in shown  # 가짜 저장본의 받은 날은 scope.FETCHED_ON과 같다


def test_load_with_a_bad_unit_fails_after_loading_the_rest(load_env: RawCache, capsys) -> None:
    save(load_env, BAD, items_for(BAD, 2, buildYear="99999"))
    save(load_env, AFTER, items_for(AFTER, 3))
    assert ingest.main(["load", *TWO_MONTHS]) == 1
    shown = capsys.readouterr().err
    assert "넣기 끝: 단위 1개, 행 3개. 넣지 못한 단위 1개" in shown
    assert "ERROR 넣지 못함: 11110/202407: DB가 받지 않는 값이 있습니다" in shown


def test_load_of_data_fetched_on_another_day_warns(load_env: RawCache, capsys) -> None:
    load_env.write(
        BAD,
        [make_page(items_for(BAD, 1))],
        total_count=1,
        rows_per_page=1000,
        fetched_at=datetime(2027, 1, 5, 3, 0, tzinfo=UTC),
    )
    assert ingest.main(["load", *TWO_MONTHS]) == 0
    assert "WARNING DB의 자료를 API에서 받은 날은 2027-01-05인데" in capsys.readouterr().err


def test_load_reports_unknown_tags(tmp_path, db_conn: psycopg.Connection) -> None:
    cache = RawCache(tmp_path / "raw")
    key = UnitKey("11110", "202407")
    cache.write(key, [make_page([make_item(newField="x")])], total_count=1, rows_per_page=1000, fetched_at=FETCHED_AT)
    assert run_load(db_conn, cache, [key]).unknown_tags == {"newField"}


def test_load_refuses_while_another_load_runs(tmp_path, db_conn: psycopg.Connection) -> None:
    other = psycopg.connect(**load_settings().db.connect_kwargs(), autocommit=True)
    try:
        with db.loader_lock(other), pytest.raises(LoaderBusyError):
            run_load(db_conn, RawCache(tmp_path), [UnitKey("11110", "202407")])
    finally:
        other.close()


# ---- 받기


def test_fetch_says_how_much_is_new_before_the_first_request(tmp_path, fake_time: FakeTime, caplog) -> None:
    caplog.set_level(logging.INFO)
    cache = RawCache(tmp_path / "raw")
    save(cache, BAD, items_for(BAD, 1))
    known_at_first_request: list[str] = []
    answer = api_for({("11110", "202406"): 1, ("11110", "202408"): 1}, fake_time)

    def handle(request: httpx.Request) -> httpx.Response:
        if not known_at_first_request:
            known_at_first_request.extend(caplog.messages)
        return answer.handle_request(request)

    with RtmsClient(
        cache, FAKE_KEY, transport=httpx.MockTransport(handle), sleep=fake_time.sleep, clock=fake_time.clock
    ) as client:
        run_fetch(client, [BEFORE, BAD, AFTER])
    (plan,) = known_at_first_request
    assert plan == (
        f"단위 3개 가운데 저장본이 있는 것 1개, 새로 받을 것 2개. 저장본 폴더: {(tmp_path / 'raw').as_posix()}"
    )


def test_fetch_names_every_broken_folder_and_sends_nothing(tmp_path, fake_time: FakeTime, caplog) -> None:
    """앞 단위를 받은 뒤에 멈추지 않는다. 온전하지 않은 폴더를 한 번에 다 알리고 요청은 하나도 보내지 않는다."""
    cache = RawCache(tmp_path / "raw")
    for key in (BAD, AFTER):
        cache.unit_dir(key).mkdir(parents=True)
    with (
        RtmsClient(cache, FAKE_KEY, transport=api_for({("11110", "202406"): 1}, fake_time)) as client,
        pytest.raises(CacheError, match="폴더가 2개 있어 요청을 하나도 보내지 않고"),
    ):
        run_fetch(client, [BEFORE, BAD, AFTER])
    assert client.requests_sent == 0
    assert [message.split(":")[0] for message in caplog.messages] == ["11110/202407", "11110/202408"]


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

    with (
        RtmsClient(
            cache, FAKE_KEY, transport=httpx.MockTransport(handle), sleep=fake_time.sleep, clock=fake_time.clock
        ) as client,
        pytest.raises(ApiLimitError),
    ):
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
