"""공식 API에 요청을 보내는 규칙. 실거래가(api.py)와 법령(law/client.py)을 받는 코드가 함께 쓴다.

지키는 것(데이터와 인증키 규칙):
- 응답을 받은 뒤(실패했으면 실패한 뒤) 1초 이상 쉬고 다음 요청을 보낸다.
- 어떤 오류에도 재시도하지 않는다.
- 한 번 실행에 보낼 요청 수에 상한을 둔다.
- 인증키는 URL에만 싣는다. 돌려주는 본문과 오류 메시지에 들어갈 글자는 모두 redact()를 거친다. 본문까지 가리는 것은 법제처의
  목록 응답처럼 요청한 주소를 키와 함께 되돌려주는 API가 있어서다.
- 오류로 끝난 응답은 HTTP 상태, 머리, 본문을 인증키를 가린 채 저장본 폴더의 _errors/에 남긴다. 한도 오류처럼 받아 본 적이
  없는 응답은 실제 모양을 모른다. 일부러 오류를 내 보지 않고, 받게 되면 그때의 원문이 남게 한 것이다.

받은 것을 저장하는 일과, 저장본이 있으면 요청하지 않는 일은 부르는 쪽이 한다.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path

import httpx

from .errors import ApiError, ApiLimitError, DataFormatError, MissingKeyError, RequestBudgetError
from .logs import MASK, redact

DEFAULT_INTERVAL_S = 1.0
TIMEOUT_S = 30.0
# 오류 응답의 원문을 남기는 폴더. 저장본 폴더 바로 아래에 둔다.
ERROR_FOLDER = "_errors"
# 오류 응답 기록에 남기는 본문 글자 수의 상한. 2026-12-21에 받은 관문 오류는 286 B였다.
MAX_ERROR_BODY_CHARS = 20_000
# 오류 메시지에 싣는 본문의 글자 수.
SNIPPET_CHARS = 200
# 값을 남기지 않는 응답 머리. 인증키는 아니지만 세션을 가리키는 값이 올 수 있다.
_MASKED_HEADERS = frozenset({"set-cookie", "cookie", "authorization", "proxy-authorization"})


class Requester:
    """API 하나에 쓰는 요청기. 인증키는 key_param이라는 이름의 URL 인자로 나간다.

    key_env는 키가 없을 때 채우라고 알릴 .env의 이름이다. quote_body가 False면 오류 메시지에 본문을 싣지 않고 원문을 남긴
    자리만 적는다(화면에 나오면 안 되는 글이 본문에 섞일 수 있는 API에 쓴다).
    """

    def __init__(
        self,
        saved_root: Path,
        *,
        key: str | None,
        key_param: str,
        key_env: str,
        max_requests: int,
        quote_body: bool = True,
        interval_s: float = DEFAULT_INTERVAL_S,
        timeout_s: float = TIMEOUT_S,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._errors_dir = Path(saved_root) / ERROR_FOLDER
        self._key = key
        self._key_param = key_param
        self._key_env = key_env
        self._max_requests = max_requests
        self._quote_body = quote_body
        self._interval = interval_s
        self._timeout = timeout_s
        self._transport = transport
        self._sleep = sleep
        self._clock = clock
        self._http: httpx.Client | None = None
        self._last_done: float | None = None  # 앞 요청의 응답을 받았거나 실패한 때
        self.now = now
        self.requests_sent = 0

    def close(self) -> None:
        if self._http is not None:
            self._http.close()
            self._http = None

    def ask[T](
        self,
        url: str,
        params: Mapping[str, str | int],
        check: Callable[[bytes], T],
        *,
        what: str,
        error_name: str,
    ) -> tuple[bytes, T]:
        """요청 하나를 보내고, 키를 가린 본문과 그것을 check로 읽은 값을 돌려준다.

        check는 본문이 정상 응답이 아니면 ApiError(서버가 알린 오류)나 DataFormatError(모르는 모양)를 낸다. 그러면 원문을
        남기고 그 자리를 메시지에 붙여 다시 낸다. check도 가린 본문만 받으므로 그 메시지에는 키가 들 수 없다. 오류가 HTTP
        403에 XML로 오기도 해서(2026-12-21에 봄) 상태보다 본문을 먼저 본다. what은 메시지에서 이 요청을 부르는 말, error_name은
        남기는 파일의 이름이다. params에 키를 넣지 않는다.
        """
        response = self._send(url, params, what)
        status = response.status_code
        try:
            body = self._masked_body(response)
            result = check(body)
        except ApiError as exc:
            saved = self._keep_error(response, error_name, url, params)
            raise type(exc)(exc.code, f"{what}(HTTP {status}): {exc.message}. {saved}") from None
        except DataFormatError as exc:
            saved = self._keep_error(response, error_name, url, params)
            shown = f"{self._snippet(response)}. {saved}" if self._quote_body else saved
            if status == 429:
                raise ApiLimitError("HTTP 429", f"{what}: 요청이 너무 많다는 응답입니다: {shown}") from None
            if status != 200:
                raise ApiError(f"HTTP {status}", f"{what}: {shown}") from None
            raise DataFormatError(f"{what}: {exc}. {saved}") from None
        if status != 200:
            saved = self._keep_error(response, error_name, url, params)
            raise ApiError(f"HTTP {status}", f"{what}: 정상 응답 모양인데 HTTP 상태가 200이 아닙니다. {saved}")
        return body, result

    def _send(self, url: str, params: Mapping[str, str | int], what: str) -> httpx.Response:
        if self._key is None:
            raise MissingKeyError(
                f"{what}: 저장본이 없어 API에서 받아야 하는데 {self._key_env}가 없습니다. .env에 적어 주세요."
            )
        if self.requests_sent >= self._max_requests:
            raise RequestBudgetError(
                f"이번 실행에 쓰기로 한 요청 {self._max_requests}건을 다 썼습니다. 다음에 같은 명령을 실행하면 이어서 받습니다."
            )
        self._wait_turn()
        if self._http is None:
            self._http = httpx.Client(timeout=self._timeout, transport=self._transport)
        self.requests_sent += 1
        try:
            return self._http.get(url, params={self._key_param: self._key, **params})
        except httpx.HTTPError as exc:
            raise ApiError(None, self._mask(f"{what} 요청이 실패했습니다: {type(exc).__name__}: {exc}")) from None
        finally:
            self._last_done = self._clock()

    def _wait_turn(self) -> None:
        """앞 요청이 끝난 때부터 간격을 잰다. 보낸 때부터 재면 응답이 늦을수록 덜 쉬고, 1초를 넘기면 쉬지 않는다."""
        if self._last_done is None:
            return
        remaining = self._interval - (self._clock() - self._last_done)
        if remaining > 0:
            self._sleep(remaining)

    def _mask(self, text: str) -> str:
        return redact(text, [self._key])

    def _masked_body(self, response: httpx.Response) -> bytes:
        try:
            text = response.content.decode("utf-8")
        except UnicodeDecodeError:
            raise DataFormatError("UTF-8로 읽을 수 없는 응답입니다") from None
        return self._mask(text).encode("utf-8")

    def _snippet(self, response: httpx.Response) -> str:
        """오류 메시지에 실을 본문의 앞부분."""
        # 먼저 가리고 자른다. 자른 뒤에 가리면 자른 자리에 걸친 키의 앞부분이 키 전체와 달라 가려지지 않는다.
        text = " ".join(response.content.decode("utf-8", errors="replace").split())
        return self._mask(text)[:SNIPPET_CHARS]

    def _keep_error(self, response: httpx.Response, name: str, url: str, params: Mapping[str, str | int]) -> str:
        """오류로 끝난 응답의 원문을 _errors/에 파일 하나로 남기고, 오류 메시지에 붙일 한 문장을 돌려준다.

        남기지 못해도 원래 오류를 가리지 않게 여기서 예외를 올리지 않는다.
        """
        text = self._mask(response.text)
        now = self.now()
        record: dict[str, object] = {
            "captured_at": now.isoformat(),
            "request": {"url": url, **params},
            "http_status": response.status_code,
            "reason_phrase": response.reason_phrase,
            "http_version": response.http_version,
            "headers": [
                [header, MASK if header.lower() in _MASKED_HEADERS else self._mask(value)]
                for header, value in response.headers.items()
            ],
            "body_bytes": len(response.content),
            "body_text": text[:MAX_ERROR_BODY_CHARS],
            "body_truncated": len(text) > MAX_ERROR_BODY_CHARS,
            "note": "인증키는 ***로 가렸고 요청의 인증키는 적지 않았다. 쿠키와 인증 머리의 값도 가렸다.",
        }
        path = self._errors_dir / f"{now:%Y%m%dT%H%M%S}Z_{name}.json"
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError as exc:
            return f"응답 원문은 남기지 못했습니다({type(exc).__name__})"
        return f"응답 원문을 {path.as_posix()}에 남겼습니다(인증키는 가렸습니다)"
