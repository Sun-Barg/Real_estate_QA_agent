"""비밀 값 가리기 시험: 글에 바뀌어 적힌 모양, 로그에 붙는 traceback, 잡히지 않은 예외.

명령마다 가릴 값을 빠뜨리지 않고 넘기는지는 test_command_secrets.py와 test_ask.py가, 받기(fetch)의 오류 글과 오류 응답
기록은 test_api.py가 본다.
"""

from __future__ import annotations

import io
import json
import logging
import os
import subprocess
import sys

import pytest
from fakes import FAKE_DB_PASSWORD, FAKE_KEY, FAKE_QUOTED_SECRET, FAKE_SPACED_SECRET

from real_estate_qa_agent.logs import configure_logging, redact

ENCODED_KEY = "FAKE%2BKEY%2Ffor%3Dtests"  # FAKE_KEY를 URL에 넣을 때의 모양. 포털의 Encoding 키가 이 모양이다.


@pytest.mark.parametrize("given", [FAKE_KEY, ENCODED_KEY])  # .env에 적은 것이 Decoding 키일 때, Encoding 키일 때
@pytest.mark.parametrize(
    "shape",
    [
        FAKE_KEY,
        ENCODED_KEY,
        "FAKE%2bKEY%2ffor%3dtests",  # 소문자로 적은 퍼센트 인코딩
        r"FAKE+KEY\/for=tests",  # 빗금을 \/로 적는 JSON
        r"FAKE\u002BKEY/for\u003dtests",  # 글자를 번호로 적는 JSON
        "FAKE&#43;KEY&#x2F;for&#x3d;tests",  # XML과 HTML의 엔티티
    ],
)
def test_key_is_masked_in_every_shape_it_is_written_in(given: str, shape: str) -> None:
    """serviceKey= 뒤의 값은 따로 가린다. 여기서는 키가 다른 자리에 나온 경우를 본다."""
    assert redact(f"앞 {shape} 뒤", [given]) == "앞 *** 뒤"


@pytest.mark.parametrize(
    "shape",
    [
        FAKE_QUOTED_SECRET,
        r"FAKE\"QUOTED\\SECRET-for-tests",  # JSON
        "FAKE%22QUOTED%5CSECRET-for-tests",  # URL
        r"FAKE&quot;QUOTED\SECRET-for-tests",  # XML
    ],
)
def test_secret_with_quotes_is_masked_in_every_shape(shape: str) -> None:
    assert redact(f"<{shape}>", [FAKE_QUOTED_SECRET]) == "<***>"


@pytest.mark.parametrize(
    "shape", [FAKE_SPACED_SECRET, "FAKE+SPACED+SECRET-for-tests", "FAKE%20SPACED%20SECRET-for-tests"]
)
def test_secret_with_spaces_is_masked_in_urls(shape: str) -> None:
    assert redact(f"<{shape}>", [FAKE_SPACED_SECRET]) == "<***>"


def test_secret_that_contains_another_one_is_masked_whole() -> None:
    """두 계정의 비밀번호를 비슷하게 지은 경우다. 짧은 것부터 가리면 긴 것의 나머지가 남는다."""
    short = FAKE_DB_PASSWORD.removesuffix("-for-tests")
    assert redact(f"{FAKE_DB_PASSWORD} {short}", [short, FAKE_DB_PASSWORD]) == "*** ***"


def test_other_text_is_left_alone() -> None:
    text = "FAKE-KEY/for=tests, FAKE+KEY, 100%, serviceKey"
    assert redact(text, [FAKE_KEY, None, ""]) == text


@pytest.mark.parametrize(
    ("text", "masked"),
    [
        ("https://x/?serviceKey=abc%2B&pageNo=1", "https://x/?serviceKey=***&pageNo=1"),
        ("https://x/?OC=abc&target=eflaw", "https://x/?OC=***&target=eflaw"),
        ("https://x/?target=eflaw&OC=abc", "https://x/?target=eflaw&OC=***"),
        ("<a>/x?target=eflaw&amp;OC=abc&amp;MST=1</a>", "<a>/x?target=eflaw&amp;OC=***&amp;MST=1</a>"),
        (
            "https://x/?DOC=abc, OC=abc",
            "https://x/?DOC=abc, OC=abc",
        ),  # 주소의 인자가 아니면 두 글자만으로 가리지 않는다
    ],
)
def test_key_parameter_is_masked_without_knowing_the_key(text: str, masked: str) -> None:
    assert redact(text) == masked


def test_json_can_still_be_read_after_the_key_at_the_end_of_an_address_is_masked() -> None:
    text = json.dumps({"글": '<a href="https://x/?OC=a/b">1</a> <a href="https://x/?serviceKey=a/b">2</a>'})
    for written in (text, text.replace("/", r"\/")):
        assert json.loads(redact(written)) == {
            "글": '<a href="https://x/?OC=***">1</a> <a href="https://x/?serviceKey=***">2</a>'
        }


def test_traceback_attached_to_a_log_record_is_masked() -> None:
    stream = io.StringIO()
    configure_logging([FAKE_KEY], stream=stream)
    try:
        raise RuntimeError(f"cannot open {ENCODED_KEY}")
    except RuntimeError:
        logging.getLogger("real_estate_qa_agent").exception("멈춤: %s", FAKE_KEY)
    shown = stream.getvalue()
    assert "ERROR 멈춤: ***\nTraceback (most recent call last):" in shown
    assert shown.endswith("\nRuntimeError: cannot open ***\n")


PROGRAM = """
import sys
from real_estate_qa_agent.logs import configure_logging
if sys.argv[1] == "masked":
    configure_logging(sys.argv[2:])
try:
    raise ValueError("inner " + sys.argv[2])
except ValueError as exc:
    raise {kind}("outer " + sys.argv[3]) from exc
"""


@pytest.mark.parametrize("kind", ["RuntimeError", "KeyboardInterrupt"])
def test_uncaught_exception_is_masked_and_ends_the_same_way(kind: str) -> None:
    """파이썬은 잡히지 않은 예외를 로그를 거치지 않고 찍는다. 실제로 그렇게 끝나는 프로그램을 따로 돌려 본다.

    가린 것 말고는 글도 종료 코드도 가리개를 두지 않았을 때와 같아야 한다. Ctrl+C로 끝났을 때의 종료 코드는 1이 아니다.
    """

    def run(mode: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-c", PROGRAM.format(kind=kind), mode, FAKE_KEY, ENCODED_KEY],
            env={**os.environ, "PYTHON_COLORS": "0"},
            capture_output=True,
            encoding="utf-8",
            timeout=60,
            check=False,
        )

    plain, masked = run("plain"), run("masked")
    assert f"ValueError: inner {FAKE_KEY}\n" in plain.stderr and f"{kind}: outer {ENCODED_KEY}\n" in plain.stderr
    assert masked.stderr == plain.stderr.replace(FAKE_KEY, "***").replace(ENCODED_KEY, "***")
    assert masked.returncode == plain.returncode != 0
    assert masked.stdout == ""
