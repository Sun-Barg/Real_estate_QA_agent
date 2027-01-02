"""요청 규칙(requester.py)의 시험.

요청 간격, 재시도하지 않기, 요청 수 상한, 오류 응답 남기기는 거래를 받는 코드를 거쳐 tests/test_api.py가 본다. 여기서는 그
코드가 쓰지 않는 것을 본다: 돌려주는 본문의 키 가리기와, 오류 메시지에 본문을 싣지 않는 설정.
"""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
from fakes import FAKE_KEY, FakeTime

from real_estate_qa_agent.errors import ApiError, ApiLimitError, DataFormatError, IngestError, MissingKeyError
from real_estate_qa_agent.requester import Requester

QUOTED = "화면에 나오면 안 되는 글"


def requester(root: Path, answer: httpx.Response, **options) -> Requester:
    time = FakeTime()
    settings = {"key": FAKE_KEY, "key_param": "k", "key_env": "FAKE_ENV", "max_requests": 5, **options}
    return Requester(
        root, transport=httpx.MockTransport(lambda _: answer), sleep=time.sleep, clock=time.clock, **settings
    )


def ask(client: Requester, check=lambda body: body):
    return client.ask("https://x.invalid/list", {"q": "가짜"}, check, what="가짜 목록", error_name="fake")


def refuse(body: bytes) -> None:
    raise DataFormatError("처음 보는 응답 모양입니다")


def refuse_as_limit(body: bytes) -> None:
    raise ApiLimitError("22", "한도")


def test_key_in_the_answer_is_masked_before_anyone_sees_it(tmp_path: Path) -> None:
    """법제처의 목록 응답에는 요청한 주소가 키와 함께 들어 온다. 저장본에도 키가 남지 않아야 한다."""
    answer = httpx.Response(200, content=f"<a>글 /x?k={FAKE_KEY}&amp;n=1 끝</a>".encode())
    body, seen = ask(requester(tmp_path, answer))
    assert body == seen == "<a>글 /x?k=***&amp;n=1 끝</a>".encode()


def test_answer_that_is_not_utf8_is_refused_and_kept(tmp_path: Path) -> None:
    with pytest.raises(DataFormatError, match="가짜 목록: UTF-8로 읽을 수 없는 응답입니다"):
        ask(requester(tmp_path, httpx.Response(200, content="글".encode("cp949"))))
    assert len(list((tmp_path / "_errors").iterdir())) == 1


@pytest.mark.parametrize(
    ("status", "check", "kind"),
    [
        (200, refuse, DataFormatError),
        (200, refuse_as_limit, ApiLimitError),
        (429, refuse, ApiLimitError),
        (500, refuse, ApiError),
        (500, lambda body: body, ApiError),
    ],
)
def test_body_stays_out_of_the_message_when_asked(tmp_path: Path, status: int, check, kind: type[IngestError]) -> None:
    """시험 질문의 글이 섞일 수 있는 API에 쓴다. 메시지에는 원문을 남긴 자리만 적고, 원문은 그 파일에 있다."""
    answer = httpx.Response(status, content=QUOTED.encode())
    with pytest.raises(kind) as caught:
        ask(requester(tmp_path, answer, quote_body=False), check)
    (record,) = (tmp_path / "_errors").iterdir()
    assert QUOTED not in str(caught.value)
    assert record.as_posix() in str(caught.value)
    assert json.loads(record.read_text(encoding="utf-8"))["body_text"] == QUOTED


def test_missing_key_names_the_variable_to_fill_in(tmp_path: Path) -> None:
    with pytest.raises(MissingKeyError, match="가짜 목록: .*FAKE_ENV가 없습니다"):
        ask(requester(tmp_path, httpx.Response(200), key=None))
