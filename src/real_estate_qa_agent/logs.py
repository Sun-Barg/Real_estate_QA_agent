"""로그 설정과 인증키 가리기.

공공데이터포털 인증키는 요청 URL의 serviceKey 값으로, 법제처 인증키는 OC 값으로 나간다. URL이 로그, 오류 메시지, 화면에
찍히면 키가 새므로 다음 세 가지를 함께 쓴다.
- httpx와 httpcore 로거를 WARNING으로 올린다. httpx는 INFO에서 요청 URL을 그대로 찍는다.
- 로그는 찍기 직전의 글 전체를, 오류 메시지는 만들 때 redact()에 통과시켜 키를 *** 로 바꾼다.
- 잡히지 않은 예외의 traceback도 redact()를 거쳐 찍는다. 파이썬은 이것을 로그를 거치지 않고 화면에 바로 찍는다.

가릴 값은 명령마다 Settings.secrets()(config.py)를 그대로 넘긴다. 모델 API 키와 DB 비밀번호는 URL에 실리지 않지만,
오류 메시지에 섞여 나오는 일을 막으려고 함께 가린다.

anthropic 로거도 WARNING으로 올린다. 환경 변수 ANTHROPIC_LOG=debug가 있으면 SDK가 요청 본문을 DEBUG로 찍어
평가 문항의 글과 도구 결과가 화면에 나오기 때문이다.
"""

from __future__ import annotations

import io
import logging
import re
import sys
from collections.abc import Iterable
from contextlib import redirect_stderr
from types import TracebackType
from typing import IO
from urllib.parse import quote, unquote
from xml.sax.saxutils import escape

MASK = "***"
# 키가 실리는 URL 인자의 이름. OC는 두 글자라 다른 글에도 나올 수 있어 인자의 자리(?나 & 바로 뒤)에서만 가린다. XML은 &를
# &amp;로 적으므로 ;도 본다. 법제처의 목록 응답에는 이 모양의 주소가 키와 함께 들어 온다(법령상세링크).
# 값은 역슬래시에서도 끝난다. JSON에서 키로 끝나는 주소 바로 뒤에는 \"가 오는데, 역슬래시까지 지우면 가린 글을 JSON으로
# 읽을 수 없다. 빗금을 적은 \/만 값으로 본다.
_KEY_PARAM = re.compile(r"(serviceKey=|(?<=[?&;])OC=)(?:\\/|[^&\s'\"<>\\])+", re.IGNORECASE)


def _shapes(char: str) -> str:
    """비밀 값의 글자 하나가 글에 나올 수 있는 모양들의 정규식.

    영문자와 숫자는 어디서나 그대로다. 나머지('+', '/', '=', 따옴표 등)는 적는 곳에 따라 바뀐다. URL은 %2B나 %2b,
    JSON은 \\/, \\", \\u002B, XML과 HTML은 &#43;, &#x2B;, &amp;로 적는다.
    """
    if char.isascii() and char.isalnum():
        return char
    fixed = {char, "\\" + char, escape(char, {'"': "&quot;", "'": "&apos;"})}
    if char == " ":
        fixed.add("+")  # URL의 질의 문자열에서는 빈칸을 +로도 적는다
    encoded = re.escape(quote(char, safe=""))
    code = ord(char)
    return f"(?:{'|'.join(map(re.escape, fixed))}|(?i:{encoded}|&#0*{code};|&#x0*{code:x};|\\\\u{code:04x}))"


def redact(text: str, secrets: Iterable[str | None] = ()) -> str:
    """text 안의 비밀 값과, URL에서 serviceKey=나 OC= 뒤의 값을 가린다. 비밀 값은 URL, JSON, XML에서 바뀌어 적힌 모양도
    가린다(_shapes).

    퍼센트 인코딩된 채로 받은 값(포털의 Encoding 키)은 푼 모양도 가린다. 요청을 보낼 때는 풀어서 쓰기 때문이다
    (api.normalize_service_key).
    """
    values = {value for secret in secrets if secret for value in (secret, unquote(secret))}
    for value in sorted(values, key=len, reverse=True):  # 한 값이 다른 값의 일부여도 긴 것이 통째로 가려지게
        text = re.sub("".join(map(_shapes, value)), MASK, text)
    return _KEY_PARAM.sub(r"\g<1>" + MASK, text)


class RedactingFormatter(logging.Formatter):
    """찍기 직전의 글 전체를 redact()로 가린다. 메시지뿐 아니라 로그에 붙는 traceback(exc_info)까지 든다."""

    def __init__(self, secrets: Iterable[str | None]) -> None:
        super().__init__("%(asctime)s %(levelname)s %(message)s", "%H:%M:%S")
        self._secrets = tuple(secrets)

    def format(self, record: logging.LogRecord) -> str:
        return redact(super().format(record), self._secrets)


def _mask_uncaught(secrets: tuple[str | None, ...]) -> None:
    """잡히지 않은 예외의 traceback을 가려서 찍게 한다. 파이썬이 찍는 글을 받아서 가리고(색은 빠진다) 종료 코드는 그대로다.

    traceback 모듈로 글을 따로 만들지 않는 것은 종료 코드 때문이다. 그렇게 하면 Ctrl+C로 끝났을 때의 코드(셸에서 130)가
    1로 바뀐다(Python 3.13.18에서 봄).
    """

    def hook(kind: type[BaseException], error: BaseException, trace: TracebackType | None) -> None:
        with redirect_stderr(io.StringIO()) as written:
            sys.__excepthook__(kind, error, trace)
        print(redact(written.getvalue(), secrets), file=sys.stderr, end="")

    sys.excepthook = hook


def configure_logging(
    secrets: Iterable[str | None] = (),
    stream: IO[str] | None = None,
    level: int = logging.INFO,
) -> None:
    """명령줄 실행용 로그 설정. 루트 로거에 비밀 값을 가려 찍는 처리기 하나만 두고, 잡히지 않은 예외도 가려 찍게 한다."""
    secrets = tuple(secrets)
    handler = logging.StreamHandler(stream)
    handler.setFormatter(RedactingFormatter(secrets))
    _mask_uncaught(secrets)
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)
    # httpx2와 httpcore2는 anthropic SDK(2.x)가 쓰는 HTTP 라이브러리다. 요청 줄을 INFO로 찍는다.
    for name in ("httpx", "httpcore", "httpx2", "httpcore2", "anthropic"):
        logging.getLogger(name).setLevel(logging.WARNING)
