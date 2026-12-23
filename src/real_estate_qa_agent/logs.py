"""로그 설정과 인증키 가리기.

공공데이터포털 인증키는 요청 URL의 serviceKey 값으로 나간다. URL이 로그, 오류 메시지, 화면에 찍히면
키가 새므로 다음 두 가지를 함께 쓴다.
- httpx와 httpcore 로거를 WARNING으로 올린다. httpx는 INFO에서 요청 URL을 그대로 찍는다.
- 모든 로그 기록과 오류 메시지를 redact()에 통과시켜 키를 *** 로 바꾼다.

모델 API 키와 DB 비밀번호는 URL에 실리지 않지만, 오류 메시지에 섞여 나오는 일을 막으려고 같은 가리개에
함께 넘긴다(ask.py, role.py).

anthropic 로거도 WARNING으로 올린다. 환경 변수 ANTHROPIC_LOG=debug가 있으면 SDK가 요청 본문을 DEBUG로 찍어
평가 문항의 글과 도구 결과가 화면에 나오기 때문이다.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterable
from typing import IO
from urllib.parse import quote, quote_plus

MASK = "***"
_SERVICE_KEY_PARAM = re.compile(r"(serviceKey=)[^&\s'\"<>]+", re.IGNORECASE)


def redact(text: str, secrets: Iterable[str | None] = ()) -> str:
    """text 안의 비밀 값을 가린다. 원래 모양, URL 인코딩한 모양, JSON 글에 든 모양, serviceKey= 뒤의 값을 가린다."""
    for secret in secrets:
        if not secret:
            continue
        in_json = json.dumps(secret, ensure_ascii=False)[1:-1]  # 따옴표나 역슬래시가 있으면 원래 모양과 다르다
        for form in {secret, quote(secret, safe=""), quote_plus(secret), in_json}:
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
    # httpx2와 httpcore2는 anthropic SDK(2.x)가 쓰는 HTTP 라이브러리다. 요청 줄을 INFO로 찍는다.
    for name in ("httpx", "httpcore", "httpx2", "httpcore2", "anthropic"):
        logging.getLogger(name).setLevel(logging.WARNING)
