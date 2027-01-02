"""받기(fetch) 시험: 저장본, 쪽 나누기, 멈추기, 요청 간격, 요청 수 상한, 인증키 가리기, 오류 응답 남기기.

API는 httpx.MockTransport로 흉내 낸다. 실제 네트워크에는 나가지 않는다.
"""

from __future__ import annotations

import io
import json
import logging
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from fakes import FAKE_KEY, FakeTime, gateway_error, make_item, make_page

from real_estate_qa_agent.api import BASE_URL, RtmsClient, normalize_service_key
from real_estate_qa_agent.cache import RawCache, UnitKey
from real_estate_qa_agent.errors import (
    ApiError,
    ApiLimitError,
    CacheError,
    DataFormatError,
    MissingKeyError,
    RequestBudgetError,
)
from real_estate_qa_agent.logs import configure_logging
from real_estate_qa_agent.requester import MAX_ERROR_BODY_CHARS

UNIT = UnitKey("11110", "202407")


class FakeApi:
    """요청을 기록하고, 정해 둔 응답을 차례로 돌려준다."""

    def __init__(self, responses: list[httpx.Response], time: FakeTime | None = None, latency: float = 0.2) -> None:
        self.responses = list(responses)
        self.requests: list[httpx.Request] = []
        self.sent_at: list[float] = []
        self.time = time
        self.latency = latency

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.time is not None:
            self.sent_at.append(self.time.now)
            self.time.now += self.latency
        if not self.responses:
            raise AssertionError("정해 둔 것보다 많이 요청했습니다")
        return self.responses.pop(0)


def ok(body: bytes) -> httpx.Response:
    return httpx.Response(200, content=body)


@pytest.fixture
def make_client(tmp_path, fake_time: FakeTime) -> Iterator[Callable[..., tuple[RtmsClient, FakeApi]]]:
    clients: list[RtmsClient] = []

    def build(responses: list[httpx.Response], key: str | None = FAKE_KEY, **kwargs) -> tuple[RtmsClient, FakeApi]:
        api = FakeApi(responses, fake_time)
        client = RtmsClient(
            RawCache(tmp_path / "raw"),
            key,
            transport=httpx.MockTransport(api),
            sleep=fake_time.sleep,
            clock=fake_time.clock,
            **kwargs,
        )
        clients.append(client)
        return client, api

    yield build
    for client in clients:
        client.close()


def items(n: int) -> list[dict[str, str | None]]:
    return [make_item(aptSeq=f"11110-{i:04d}") for i in range(n)]


def test_fetch_saves_and_never_requests_again(make_client, tmp_path) -> None:
    client, api = make_client([ok(make_page(items(3)))])
    unit, cached = client.fetch_unit(UNIT)
    assert (cached, unit.meta.total_count, len(api.requests)) == (False, 3, 1)
    assert (tmp_path / "raw" / "11110" / "202407" / "meta.json").is_file()

    again, cached_again = client.fetch_unit(UNIT)
    assert cached_again is True
    assert len(api.requests) == 1  # 같은 단위를 다시 요청하지 않았다
    assert again.pages == unit.pages

    # 새 실행(새 클라이언트)에서도 저장본을 쓴다. 인증키가 없어도 된다.
    later, api_later = make_client([], key=None)
    assert later.fetch_unit(UNIT)[1] is True
    assert api_later.requests == []


def test_request_parameters(make_client) -> None:
    client, api = make_client([ok(make_page(items(1)))])
    client.fetch_unit(UNIT)
    request = api.requests[0]
    assert str(request.url).startswith(BASE_URL + "?")
    params = request.url.params
    assert params["LAWD_CD"] == "11110"
    assert params["DEAL_YMD"] == "202407"
    assert params["pageNo"] == "1"
    assert params["numOfRows"] == "1000"
    assert params["serviceKey"] == FAKE_KEY


@pytest.mark.parametrize("key", [FAKE_KEY, "FAKE%2BKEY%2Ffor%3Dtests"])  # Decoding 키, Encoding 키
def test_service_key_is_url_encoded_once(make_client, key: str) -> None:
    client, api = make_client([ok(make_page(items(1)))], key=key)
    client.fetch_unit(UNIT)
    assert b"serviceKey=FAKE%2BKEY%2Ffor%3Dtests" in api.requests[0].url.query


def test_normalize_service_key() -> None:
    assert normalize_service_key("  ") is None
    assert normalize_service_key(None) is None
    assert normalize_service_key(" abc%2B ") == "abc+"


def test_pages_follow_total_count(make_client) -> None:
    client, api = make_client(
        [
            ok(make_page(items(2), total_count=5, page_no=1, num_of_rows=2)),
            ok(make_page(items(2), total_count=5, page_no=2, num_of_rows=2)),
            ok(make_page(items(1), total_count=5, page_no=3, num_of_rows=2)),
        ],
        rows_per_page=2,
    )
    unit, _ = client.fetch_unit(UNIT)
    assert [r.url.params["pageNo"] for r in api.requests] == ["1", "2", "3"]
    assert len(unit.pages) == 3
    assert unit.meta.page_files == ("page_001.xml", "page_002.xml", "page_003.xml")


def test_answer_for_another_page_is_not_saved(make_client, tmp_path) -> None:
    """서버가 쪽 번호를 무시하고 1쪽을 또 준 경우다. 건수는 맞아떨어져서 쪽 번호를 봐야만 안다."""
    client, api = make_client(
        [
            ok(make_page(items(2), total_count=4, page_no=1, num_of_rows=2)),
            ok(make_page(items(2), total_count=4, page_no=1, num_of_rows=2)),
        ],
        rows_per_page=2,
    )
    with pytest.raises(DataFormatError, match="2쪽을 요청했는데 1쪽이 왔습니다"):
        client.fetch_unit(UNIT)
    assert len(api.requests) == 2
    assert not (tmp_path / "raw" / "11110" / "202407").exists()


def test_folder_without_meta_stops_before_any_request(make_client, tmp_path) -> None:
    """v0.3까지는 쪽을 모두 받은 뒤에야 멈춰서, 다시 돌릴 때마다 같은 요청이 나갔다."""
    (tmp_path / "raw" / "11110" / "202407").mkdir(parents=True)
    client, api = make_client([ok(make_page(items(1)))])
    for _ in range(2):
        with pytest.raises(CacheError, match=r"meta\.json이 없어"):
            client.fetch_unit(UNIT)
    assert (api.requests, client.requests_sent) == ([], 0)


def test_zero_trades_is_one_request(make_client) -> None:
    client, api = make_client([ok(make_page([], total_count=0))])
    unit, _ = client.fetch_unit(UNIT)
    assert unit.meta.total_count == 0
    assert len(api.requests) == 1


def test_count_mismatch_is_not_saved(make_client, tmp_path) -> None:
    client, _ = make_client([ok(make_page(items(2), total_count=3))])
    with pytest.raises(DataFormatError, match="전체 건수"):
        client.fetch_unit(UNIT)
    assert not (tmp_path / "raw" / "11110" / "202407").exists()


def test_total_count_changing_between_pages_is_not_saved(make_client, tmp_path) -> None:
    client, _ = make_client(
        [ok(make_page(items(2), total_count=3, num_of_rows=2)), ok(make_page(items(2), total_count=4, page_no=2))],
        rows_per_page=2,
    )
    with pytest.raises(DataFormatError, match="바뀌었습니다"):
        client.fetch_unit(UNIT)
    assert not (tmp_path / "raw" / "11110" / "202407").exists()


@pytest.mark.parametrize(
    "response",
    [
        ok(gateway_error("22", "LIMITED_NUMBER_OF_SERVICE_REQUESTS_EXCEEDS_ERROR")),
        # 22를 받아 본 적은 없다. 30이 HTTP 403으로 왔으므로, 상태가 200이 아니어도 본문의 코드로 가리는지 본다.
        httpx.Response(403, content=gateway_error("22", "LIMITED_NUMBER_OF_SERVICE_REQUESTS_EXCEEDS_ERROR")),
        ok(make_page([], result_code="23", result_msg="LIMITED_NUMBER_OF_SERVICE_REQUESTS_PER_SECOND_EXCEEDS_ERROR")),
        httpx.Response(429, content=b"Too Many Requests"),
    ],
)
def test_limit_error_stops_without_retry(make_client, tmp_path, response: httpx.Response) -> None:
    client, api = make_client([response, ok(make_page(items(1)))])
    with pytest.raises(ApiLimitError):
        client.fetch_unit(UNIT)
    assert len(api.requests) == 1  # 다시 시도하지 않았다
    assert not (tmp_path / "raw" / "11110" / "202407").exists()


@pytest.mark.parametrize(
    "response",
    [
        ok(gateway_error("30", "SERVICE_KEY_IS_NOT_REGISTERED_ERROR")),
        httpx.Response(403, content=gateway_error("30", "SERVICE_KEY_IS_NOT_REGISTERED_ERROR")),
        httpx.Response(500, content=b"Internal Server Error"),
    ],
)
def test_other_errors_also_stop_without_retry(make_client, response: httpx.Response) -> None:
    client, api = make_client([response, ok(make_page(items(1)))])
    with pytest.raises(ApiError) as caught:
        client.fetch_unit(UNIT)
    assert not isinstance(caught.value, ApiLimitError)
    assert len(api.requests) == 1


def test_gateway_error_is_read_from_body_even_with_http_403(make_client, tmp_path) -> None:
    """2026-12-21에 틀린 키로 받은 관문 오류는 HTTP 403에 XML 본문이었다. HTTP 상태가 아니라 본문의 코드로 가린다."""
    response = httpx.Response(403, content=gateway_error("30", "SERVICE_KEY_IS_NOT_REGISTERED_ERROR"))
    client, api = make_client([response])
    with pytest.raises(ApiError) as caught:
        client.fetch_unit(UNIT)
    assert caught.value.code == "30"  # 'HTTP 403'이 아니다
    assert "가짜 오류 설명" in caught.value.message
    assert not isinstance(caught.value, ApiLimitError)
    assert len(api.requests) == 1
    assert not (tmp_path / "raw" / "11110" / "202407").exists()


def test_network_error_stops(tmp_path, fake_time: FakeTime) -> None:
    def fail(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"cannot reach {request.url}", request=request)

    with (
        RtmsClient(RawCache(tmp_path), FAKE_KEY, transport=httpx.MockTransport(fail)) as client,
        pytest.raises(ApiError) as caught,
    ):
        client.fetch_unit(UNIT)
    assert caught.value.__suppress_context__  # 키가 든 원래 예외를 traceback에 잇지 않는다
    assert "FAKE" not in str(caught.value)


@pytest.mark.parametrize("latency", [0.2, 3.0])  # 간격(1초)보다 빨리 온 응답과 늦게 온 응답
def test_next_request_waits_one_second_after_the_answer(make_client, fake_time: FakeTime, latency: float) -> None:
    """응답을 받은 때부터 1초를 쉰다. v0.3까지는 보낸 때부터 재서, 늦게 온 응답 뒤에는 쉬지 않고 다음 요청을 보냈다."""
    client, api = make_client(
        [ok(make_page(items(1), total_count=3, page_no=n, num_of_rows=1)) for n in (1, 2, 3)],
        rows_per_page=1,
    )
    api.latency = latency
    client.fetch_unit(UNIT)
    assert fake_time.sleeps == pytest.approx([1.0, 1.0])
    gaps = [b - a for a, b in zip(api.sent_at, api.sent_at[1:], strict=False)]
    assert gaps == pytest.approx([latency + 1.0] * 2)


def test_only_the_rest_of_the_second_is_waited(make_client, fake_time: FakeTime) -> None:
    client, _ = make_client([ok(make_page(items(1))), ok(make_page(items(1)))])
    client.fetch_unit(UNIT)
    fake_time.now += 0.7  # 받은 것을 저장하는 데 걸린 시간도 쉰 시간으로 친다
    client.fetch_unit(UnitKey("11110", "202408"))
    assert fake_time.sleeps == pytest.approx([0.3])


def test_request_after_a_failed_one_also_waits(tmp_path, fake_time: FakeTime) -> None:
    """응답을 받지 못하고 끝난 요청 뒤에도 쉰다. 지금 fetch는 오류에서 멈추지만 같은 클라이언트를 더 쓸 수는 있다."""

    def answer(request: httpx.Request) -> httpx.Response:
        fake_time.now += 30.0
        if request.url.params["DEAL_YMD"] == "202407":
            raise httpx.ReadTimeout("no answer", request=request)
        return ok(make_page(items(1)))

    with RtmsClient(
        RawCache(tmp_path / "raw"),
        FAKE_KEY,
        transport=httpx.MockTransport(answer),
        sleep=fake_time.sleep,
        clock=fake_time.clock,
    ) as client:
        with pytest.raises(ApiError):
            client.fetch_unit(UNIT)
        client.fetch_unit(UnitKey("11110", "202408"))
    assert fake_time.sleeps == pytest.approx([1.0])


def test_cache_hits_do_not_wait(make_client, fake_time: FakeTime) -> None:
    client, _ = make_client([ok(make_page(items(1)))])
    client.fetch_unit(UNIT)
    client.fetch_unit(UNIT)
    client.fetch_unit(UNIT)
    assert fake_time.sleeps == []


def test_request_budget_stops_before_sending(make_client, tmp_path) -> None:
    client, api = make_client(
        [ok(make_page(items(1), total_count=3, page_no=n, num_of_rows=1)) for n in (1, 2, 3)],
        rows_per_page=1,
        max_requests=2,
    )
    with pytest.raises(RequestBudgetError):
        client.fetch_unit(UNIT)
    assert len(api.requests) == 2
    assert not (tmp_path / "raw" / "11110" / "202407").exists()


def test_missing_key_only_matters_when_a_request_is_needed(make_client) -> None:
    client, api = make_client([], key=None)
    with pytest.raises(MissingKeyError):
        client.fetch_unit(UNIT)
    assert api.requests == []


@pytest.fixture
def captured_log() -> Iterator[io.StringIO]:
    root = logging.getLogger()
    saved = (root.handlers[:], root.level, logging.getLogger("httpx").level, logging.getLogger("httpcore").level)
    stream = io.StringIO()
    configure_logging(secrets=[FAKE_KEY], stream=stream, level=logging.DEBUG)
    yield stream
    root.handlers[:], root.level = saved[0], saved[1]
    logging.getLogger("httpx").setLevel(saved[2])
    logging.getLogger("httpcore").setLevel(saved[3])


def test_key_never_reaches_logs_or_errors(make_client, captured_log: io.StringIO) -> None:
    echo_url = httpx.Response(500, content=f"bad request {BASE_URL}?serviceKey=FAKE%2BKEY%2Ffor%3Dtests".encode())
    client, api = make_client([ok(make_page(items(1))), echo_url])
    client.fetch_unit(UNIT)  # 정상 요청: httpx가 INFO로 URL을 찍으려 한다
    with pytest.raises(ApiError) as caught:
        client.fetch_unit(UnitKey("11110", "202408"))
    logging.getLogger("real_estate_qa_agent").error("%s / %s", caught.value, api.requests[0].url)

    output = captured_log.getvalue()
    forms = (FAKE_KEY, "FAKE%2BKEY%2Ffor%3Dtests", "FAKE+KEY")
    for form in forms:
        assert form not in str(caught.value)
        assert form not in output
    assert "serviceKey=***" in output  # 가려진 채로는 남는다
    assert "HTTP Request" not in output  # httpx의 요청 로그는 WARNING 아래라 찍히지 않는다


def test_key_cut_in_half_by_the_snippet_is_masked_too(make_client) -> None:
    """오류 글에는 본문의 앞 200자만 싣는다. 키가 그 자리에 걸쳐도 앞부분이 남지 않는다."""
    client, _ = make_client([httpx.Response(500, content=("." * 195 + FAKE_KEY + "~~~").encode())])
    with pytest.raises(ApiError) as caught:
        client.fetch_unit(UNIT)
    assert "." * 195 + "***~~" in str(caught.value) and "~~~" not in str(caught.value)
    assert FAKE_KEY[:4] not in str(caught.value)


# ---- 오류로 끝난 응답의 원문 남기기
#
# 한도 오류(22, 23)는 받아 본 적이 없어 실제 모양(HTTP 상태, 머리, 본문)을 모른다. 일부러 한도를 넘겨 보지 않고,
# 받게 되면 그때의 원문이 data/raw/_errors/에 남게 했다. 아래 응답의 상태와 머리는 지어낸 것이다.

CAPTURED_AT = datetime(2026, 12, 22, 1, 2, 3, tzinfo=UTC)
LIMIT_BODY = gateway_error("22", "LIMITED_NUMBER_OF_SERVICE_REQUESTS_EXCEEDS_ERROR")
KEY_FORMS = (FAKE_KEY, "FAKE%2BKEY%2Ffor%3Dtests", "FAKE+KEY")


def error_files(tmp_path: Path) -> list[Path]:
    return sorted((tmp_path / "raw" / "_errors").glob("*"))


def test_limit_error_response_is_saved_with_status_headers_and_body(make_client, tmp_path) -> None:
    response = httpx.Response(
        429, headers={"Retry-After": "60", "Content-Type": "text/xml;charset=UTF-8"}, content=LIMIT_BODY
    )
    client, api = make_client([response, ok(make_page(items(1)))], now=lambda: CAPTURED_AT)
    with pytest.raises(ApiLimitError) as caught:
        client.fetch_unit(UNIT)

    (path,) = error_files(tmp_path)
    assert path.name == "20261222T010203Z_11110_202407_p001.json"
    record = json.loads(path.read_text(encoding="utf-8"))
    assert record["captured_at"] == "2026-12-22T01:02:03+00:00"
    assert record["request"] == {
        "url": BASE_URL,
        "LAWD_CD": "11110",
        "DEAL_YMD": "202407",
        "pageNo": 1,
        "numOfRows": 1000,
    }
    assert (record["http_status"], record["reason_phrase"]) == (429, "Too Many Requests")
    assert ["retry-after", "60"] in record["headers"]
    assert ["content-type", "text/xml;charset=UTF-8"] in record["headers"]
    assert record["body_text"] == LIMIT_BODY.decode("utf-8")
    assert (record["body_bytes"], record["body_truncated"]) == (len(LIMIT_BODY), False)

    # 화면에 찍히는 오류에도 HTTP 상태와 파일 위치가 있다. 본문의 코드로 가려 한도 오류로 멈춘 것은 전과 같다.
    assert caught.value.code == "22"
    assert "(HTTP 429)" in caught.value.message and path.as_posix() in caught.value.message
    assert len(api.requests) == 1
    assert not (tmp_path / "raw" / "11110").exists()  # 오류 기록은 받은 단위로 세지 않는다


@pytest.mark.parametrize(
    ("status", "body"),
    [
        (200, LIMIT_BODY),  # 관문 오류 모양
        (
            200,
            make_page([], result_code="23", result_msg="LIMITED_NUMBER_OF_SERVICE_REQUESTS_PER_SECOND_EXCEEDS_ERROR"),
        ),
        (403, gateway_error("30", "SERVICE_KEY_IS_NOT_REGISTERED_ERROR")),
        (429, b"Too Many Requests"),  # XML이 아닌 본문
        (500, b"Internal Server Error"),
        (200, b"<html><body>maintenance</body></html>"),
        (503, make_page([make_item()])),  # 정상 응답 모양인데 상태가 200이 아니다
    ],
)
def test_every_kind_of_error_response_leaves_one_record(make_client, tmp_path, status: int, body: bytes) -> None:
    client, _ = make_client([httpx.Response(status, content=body)])
    with pytest.raises((ApiError, DataFormatError)) as caught:
        client.fetch_unit(UNIT)
    (path,) = error_files(tmp_path)
    record = json.loads(path.read_text(encoding="utf-8"))
    assert record["http_status"] == status
    assert record["body_text"] == body.decode("utf-8")
    assert path.as_posix() in str(caught.value)


def test_saved_error_response_never_contains_the_key(make_client, tmp_path) -> None:
    address = f"{BASE_URL}?serviceKey=FAKE%2BKEY%2Ffor%3Dtests&LAWD_CD=11110"
    response = httpx.Response(
        500,
        headers={"Location": address, "X-Echo": FAKE_KEY, "Set-Cookie": "SESSION=fake-session-value; Path=/"},
        content=f"bad request {address} key={FAKE_KEY}".encode(),
    )
    client, _ = make_client([response])
    with pytest.raises(ApiError) as caught:
        client.fetch_unit(UNIT)

    (path,) = error_files(tmp_path)
    saved = path.read_text(encoding="utf-8")
    for form in KEY_FORMS:
        assert form not in saved
        assert form not in str(caught.value)
    assert "fake-session-value" not in saved  # 쿠키 값도 남기지 않는다
    record = json.loads(saved)
    assert record["body_text"] == f"bad request {BASE_URL}?serviceKey=***&LAWD_CD=11110 key=***"
    assert ["location", f"{BASE_URL}?serviceKey=***&LAWD_CD=11110"] in record["headers"]
    assert ["x-echo", "***"] in record["headers"] and ["set-cookie", "***"] in record["headers"]
    assert "serviceKey" not in record["request"]


def test_long_error_body_is_cut_and_marked(make_client, tmp_path) -> None:
    client, _ = make_client([httpx.Response(500, content=b"x" * (MAX_ERROR_BODY_CHARS + 30_000))])
    with pytest.raises(ApiError):
        client.fetch_unit(UNIT)
    record = json.loads(error_files(tmp_path)[0].read_text(encoding="utf-8"))
    assert len(record["body_text"]) == MAX_ERROR_BODY_CHARS
    assert (record["body_bytes"], record["body_truncated"]) == (MAX_ERROR_BODY_CHARS + 30_000, True)


def test_error_is_still_raised_when_the_record_cannot_be_written(make_client, tmp_path) -> None:
    (tmp_path / "raw").mkdir()
    (tmp_path / "raw" / "_errors").write_text("폴더가 있어야 할 자리에 파일이 있다", encoding="utf-8")
    client, api = make_client([ok(LIMIT_BODY), ok(make_page(items(1)))])
    with pytest.raises(ApiLimitError) as caught:
        client.fetch_unit(UNIT)
    assert caught.value.code == "22"
    assert "응답 원문은 남기지 못했습니다" in caught.value.message
    assert len(api.requests) == 1


def test_nothing_is_saved_when_there_is_no_error_response(make_client, tmp_path) -> None:
    client, _ = make_client([ok(make_page(items(1)))])
    client.fetch_unit(UNIT)
    assert error_files(tmp_path) == []

    def fail(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("cannot reach", request=request)

    with (
        RtmsClient(RawCache(tmp_path / "raw"), FAKE_KEY, transport=httpx.MockTransport(fail)) as offline,
        pytest.raises(ApiError),
    ):
        offline.fetch_unit(UnitKey("11110", "202408"))
    assert error_files(tmp_path) == []  # 응답을 받지 못했으면 남길 원문이 없다
