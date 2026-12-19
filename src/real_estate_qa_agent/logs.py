"""로그 설정과 인증키 가리기.

인증키는 요청 URL의 serviceKey 값으로 나간다. URL이 로그, 오류 메시지, 화면에 찍히면
키가 새므로 다음 두 가지를 함께 쓴다.
- httpx와 httpcore 로거를 WARNING으로 올린다. httpx는 INFO에서 요청 URL을 그대로 찍는다.
- 모든 로그 기록과 오류 메시지를 redact()에 통과시켜 키를 *** 로 바꾼다.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable
from typing import IO
from urllib.parse import quote, quote_plus

MASK = "***"
_SERVICE_KEY_PARAM = re.compile(r"(serviceKey=)[^&\s'\"<>]+", re.IGNORECASE)


def redact(text: str, secrets: Iterable[str | None] = ()) -> str:
    """text 안의 비밀 값을 가린다. 원래 모양, URL 인코딩한 모양, serviceKey= 뒤의 값을 모두 가린다."""
    for secret in secrets:
        if not secret:
            continue
        for form in {secret, quote(secret, safe=""), quote_plus(secret)}:
            text = text.replace(form, MASK)
    return _SERVICE_KEY_PARAM.sub(r"\g<1>" + MASK, text)


class RedactingFilter(logging.Filter):
    """로그 기록의 메시지를 redact()로 가린다."""

    def __init__(self, secrets: Iterable[str | None]) -> None:
        super().__init__()
        self._secrets = tuple(s for s in secrets if s)

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        cleaned = redact(message, self._secrets)
        if cleaned != message:
            record.msg = cleaned
            record.args = None
        return True


def configure_logging(
    secrets: Iterable[str | None] = (),
    stream: IO[str] | None = None,
    level: int = logging.INFO,
) -> None:
    """명령줄 실행용 로그 설정. 루트 로거에 가리개를 단 처리기 하나만 둔다."""
    handler = logging.StreamHandler(stream)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%H:%M:%S"))
    handler.addFilter(RedactingFilter(secrets))
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.WARNING)
