"""공공데이터포털 '국토교통부_아파트 매매 실거래가 상세 자료' API 받기.

지키는 것(데이터와 인증키 규칙, 결정 5):
- 받은 단위는 저장소(data/raw/)에서 읽고 다시 요청하지 않는다.
- 응답을 받은 뒤(실패했으면 실패한 뒤) 1초 이상 쉬고 다음 요청을 보낸다(기술문서의 초당 최대 30 tps보다 훨씬 느리게).
- 어떤 오류에도 재시도하지 않는다. 한도 오류(22, 23)는 ApiLimitError로 알린다.
- 한 번 실행에 보낼 요청 수에 상한을 둔다(하루 한도 10,000보다 아래).
- 인증키는 URL에만 실리고, 오류 메시지에 들어갈 글자는 모두 redact()를 거친다.
- 오류로 끝난 응답은 HTTP 상태, 머리, 본문을 인증키를 가린 채 data/raw/_errors/에 남긴다. 한도 오류(22, 23)는
  받아 본 적이 없어 실제 모양을 모른다. 일부러 한도를 넘겨 보지 않고, 받게 되면 그때의 원문이 남게 한 것이다.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Self
from urllib.parse import unquote

import httpx

from .cache import CachedUnit, RawCache, UnitKey
from .errors import ApiError, ApiLimitError, DataFormatError, MissingKeyError, RequestBudgetError
from .logs import MASK, redact
from .parse import Envelope, parse_envelope

BASE_URL = "https://apis.data.go.kr/1613000/RTMSDataSvcAptTradeDev/getRTMSDataSvcAptTradeDev"
# 한 쪽에 받을 건수. 기술문서에 최댓값이 없어, 첫 적재에서 실제로 1,000건씩 오는지 확인한다.
# 덜 오면 단위 전체 건수 확인에서 걸려 저장하지 않는다.
DEFAULT_ROWS_PER_PAGE = 1000
DEFAULT_INTERVAL_S = 1.0
DEFAULT_MAX_REQUESTS = 9000
TIMEOUT_S = 30.0
# 오류 응답 기록에 남기는 본문 글자 수의 상한. 2026-12-21에 받은 관문 오류는 286 B였다.
MAX_ERROR_BODY_CHARS = 20_000
# 값을 남기지 않는 응답 머리. 인증키는 아니지만 세션을 가리키는 값이 올 수 있다.
_MASKED_HEADERS = frozenset({"set-cookie", "cookie", "authorization", "proxy-authorization"})


def normalize_service_key(raw: str | None) -> str | None:
    """포털의 Encoding 키(%로 인코딩된 것)가 들어오면 한 번 풀어 Decoding 키로 맞춘다.

    httpx가 요청할 때 값을 다시 인코딩하므로, 인코딩된 키를 그대로 쓰면 두 번 인코딩되어
    '등록되지 않은 서비스키'(30) 오류가 난다.
    """
    if raw is None:
        return None
    key = raw.strip()
    if not key:
        return None
    if "%" in key:
        key = unquote(key)
    return key


class RtmsClient:
    def __init__(
        self,
        cache: RawCache,
        service_key: str | None,
        *,
        rows_per_page: int = DEFAULT_ROWS_PER_PAGE,
        interval_s: float = DEFAULT_INTERVAL_S,
        max_requests: int = DEFAULT_MAX_REQUESTS,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.cache = cache
        self._key = normalize_service_key(service_key)
        self._rows = rows_per_page
        self._interval = interval_s
        self._max_requests = max_requests
        self._transport = transport
        self._sleep = sleep
        self._clock = clock
        self._now = now
        self._http: httpx.Client | None = None
        self._last_done: float | None = None  # 앞 요청의 응답을 받았거나 실패한 때
        self.requests_sent = 0

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def close(self) -> None:
        if self._http is not None:
            self._http.close()
            self._http = None

    def fetch_unit(self, key: UnitKey) -> tuple[CachedUnit, bool]:
        """단위 하나를 받는다. 돌려주는 bool은 저장본에서 읽었는지 여부."""
        if self.cache.has(key):
            return self.cache.read(key), True

        first_body, first = self._get_page(key, 1)
        total = first.total_count
        page_count = max(1, math.ceil(total / self._rows))
        bodies = [first_body]
        item_count = len(first.items)
        for page_no in range(2, page_count + 1):
            body, envelope = self._get_page(key, page_no)
            if envelope.total_count != total:
                raise DataFormatError(
                    f"{key}: 받는 사이에 전체 건수가 바뀌었습니다({total} → {envelope.total_count}). 저장하지 않았습니다."
                )
            bodies.append(body)
            item_count += len(envelope.items)
        if item_count != total:
            raise DataFormatError(
                f"{key}: API가 알려 준 전체 건수 {total}와 받은 항목 수 {item_count}가 다릅니다. 저장하지 않았습니다."
            )
        unit = self.cache.write(key, bodies, total_count=total, rows_per_page=self._rows, fetched_at=self._now())
        return unit, False

    def _client(self) -> httpx.Client:
        if self._http is None:
            self._http = httpx.Client(timeout=TIMEOUT_S, transport=self._transport)
        return self._http

    def _wait_turn(self) -> None:
        """앞 요청이 끝난 때부터 간격을 잰다. 보낸 때부터 재면 응답이 늦을수록 덜 쉬고, 1초를 넘기면 쉬지 않는다."""
        if self._last_done is None:
            return
        remaining = self._interval - (self._clock() - self._last_done)
        if remaining > 0:
            self._sleep(remaining)

    def _get_page(self, key: UnitKey, page_no: int) -> tuple[bytes, Envelope]:
        if self._key is None:
            raise MissingKeyError(
                f"{key}: 저장본이 없어 API에서 받아야 하는데 DATA_GO_KR_SERVICE_KEY가 없습니다. .env에 적어 주세요."
            )
        if self.requests_sent >= self._max_requests:
            raise RequestBudgetError(
                f"이번 실행에 쓰기로 한 요청 {self._max_requests}건을 다 썼습니다. 다음에 같은 명령을 실행하면 이어서 받습니다."
            )
        self._wait_turn()
        params = {
            "serviceKey": self._key,
            "LAWD_CD": key.lawd_cd,
            "DEAL_YMD": key.deal_ym,
            "pageNo": str(page_no),
            "numOfRows": str(self._rows),
        }
        self.requests_sent += 1
        try:
            response = self._client().get(BASE_URL, params=params)
        except httpx.HTTPError as exc:
            message = redact(f"{key} {page_no}쪽 요청이 실패했습니다: {type(exc).__name__}: {exc}", [self._key])
            raise ApiError(None, message) from None
        finally:
            self._last_done = self._clock()

        body = response.content
        status = response.status_code
        try:
            envelope = parse_envelope(body)
        except ApiError as exc:
            saved = self._save_error_response(key, page_no, response)
            message = redact(f"{key} {page_no}쪽(HTTP {status}): {exc.message}", [self._key])
            raise type(exc)(exc.code, f"{message}. {saved}") from None
        except DataFormatError as exc:
            saved = self._save_error_response(key, page_no, response)
            snippet = self._snippet(body)
            if status == 429:
                raise ApiLimitError(
                    "HTTP 429", f"{key} {page_no}쪽: 요청이 너무 많다는 응답입니다: {snippet}. {saved}"
                ) from None
            if status != 200:
                raise ApiError(f"HTTP {status}", f"{key} {page_no}쪽: {snippet}. {saved}") from None
            raise DataFormatError(f"{key} {page_no}쪽: {exc}. {saved}") from None
        if status != 200:
            saved = self._save_error_response(key, page_no, response)
            raise ApiError(
                f"HTTP {status}", f"{key} {page_no}쪽: 정상 응답 모양인데 HTTP 상태가 200이 아닙니다. {saved}"
            )
        if envelope.page_no is not None and envelope.page_no != page_no:
            raise DataFormatError(f"{key}: {page_no}쪽을 요청했는데 {envelope.page_no}쪽이 왔습니다")
        return body, envelope

    def _save_error_response(self, key: UnitKey, page_no: int, response: httpx.Response) -> str:
        """오류로 끝난 응답의 원문을 data/raw/_errors/에 남기고, 오류 메시지에 붙일 한 문장을 돌려준다.

        남기는 것은 HTTP 상태, 응답 머리, 본문이다. 인증키는 본문과 머리에서 가리고, 요청 주소의 serviceKey는
        적지 않는다. 남기지 못해도 원래 오류를 가리지 않게 여기서 예외를 올리지 않는다.
        """
        secrets = [self._key]
        text = redact(response.text, secrets)
        now = self._now()
        record: dict[str, object] = {
            "captured_at": now.isoformat(),
            "request": {
                "url": BASE_URL,
                "LAWD_CD": key.lawd_cd,
                "DEAL_YMD": key.deal_ym,
                "pageNo": page_no,
                "numOfRows": self._rows,
            },
            "http_status": response.status_code,
            "reason_phrase": response.reason_phrase,
            "http_version": response.http_version,
            "headers": [
                [name, MASK if name.lower() in _MASKED_HEADERS else redact(value, secrets)]
                for name, value in response.headers.items()
            ],
            "body_bytes": len(response.content),
            "body_text": text[:MAX_ERROR_BODY_CHARS],
            "body_truncated": len(text) > MAX_ERROR_BODY_CHARS,
            "note": "인증키는 ***로 가렸고 요청의 serviceKey는 적지 않았다. 쿠키와 인증 머리의 값도 가렸다.",
        }
        name = f"{now:%Y%m%dT%H%M%S}Z_{key.lawd_cd}_{key.deal_ym}_p{page_no:03d}.json"
        try:
            path = self.cache.write_error(name, record)
        except OSError as exc:
            return f"응답 원문은 남기지 못했습니다({type(exc).__name__})"
        return f"응답 원문을 {path.as_posix()}에 남겼습니다(인증키는 가렸습니다)"

    def _snippet(self, body: bytes, limit: int = 200) -> str:
        # 먼저 가리고 자른다. 자른 뒤에 가리면 자른 자리에 걸친 키의 앞부분이 키 전체와 달라 가려지지 않는다.
        text = " ".join(body.decode("utf-8", errors="replace").split())
        return redact(text, [self._key])[:limit]
