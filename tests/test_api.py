"""받기(fetch) 시험: 저장본, 쪽 나누기, 멈추기, 요청 간격, 요청 수 상한, 인증키 가리기.

API는 httpx.MockTransport로 흉내 낸다. 실제 네트워크에는 나가지 않는다.
"""

from __future__ import annotations

import io
import logging
from collections.abc import Callable, Iterator

import httpx
import pytest
from fakes import FAKE_KEY, FakeTime, gateway_error, make_item, make_page

from real_estate_qa_agent.api import BASE_URL, RtmsClient, normalize_service_key
from real_estate_qa_agent.cache import RawCache, UnitKey
from real_estate_qa_agent.errors import (
    ApiError,
    ApiLimitError,
    DataFormatError,
    MissingKeyError,
    RequestBudgetError,
)
from real_estate_qa_agent.logs import configure_logging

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

    with RtmsClient(RawCache(tmp_path), FAKE_KEY, transport=httpx.MockTransport(fail)) as client:
        with pytest.raises(ApiError) as caught:
            client.fetch_unit(UNIT)
    assert caught.value.__suppress_context__  # 키가 든 원래 예외를 traceback에 잇지 않는다
    assert "FAKE" not in str(caught.value)


def test_requests_are_at_least_one_second_apart(make_client, fake_time: FakeTime) -> None:
    client, api = make_client(
        [ok(make_page(items(1), total_count=3, page_no=n, num_of_rows=1)) for n in (1, 2, 3)],
        rows_per_page=1,
    )
    client.fetch_unit(UNIT)
    gaps = [b - a for a, b in zip(api.sent_at, api.sent_at[1:], strict=False)]
    assert len(gaps) == 2
    assert all(gap >= 1.0 for gap in gaps)
    assert fake_time.sleeps == pytest.approx([0.8, 0.8])  # 응답에 0.2초 걸렸으니 0.8초 더 쉰다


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
