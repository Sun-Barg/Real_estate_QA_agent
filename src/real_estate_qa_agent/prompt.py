"""시스템 프롬프트 글(system_prompt.md) 읽기(v0.2 결정 4).

모델이 보는 스키마 설명은 DB에서 읽어 만들지 않고, 저장소의 글 파일 하나를 그대로 보낸다. 사람이 쓴 설명
(단위, 값이 있는 기간, 단지명이 유일하지 않다는 것)이 답을 좌우하고, 평가 조건으로 "어느 글을 보냈는지"를
적으려면 글이 고정되어 있어야 하기 때문이다. 요청마다 글자가 같아야 프롬프트 캐시도 맞는다.

파일의 첫 줄은 '프롬프트 판: N', 둘째 줄은 '---'이고 그 아래가 모델에게 보내는 본문이다.

- 판 번호와 본문의 SHA-256을 실행 기록에 함께 남긴다. 본문을 고치고 판 번호를 올리지 않으면
  tests/test_prompt.py가 실패한다.
- 본문이 설명하는 열이 DB의 열과 같은지(이름, 형)도 테스트가 확인한다. 그 확인에 쓰는 것이
  documented_columns()다.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from functools import cache
from importlib.resources import files

PROMPT_FILE = "system_prompt.md"
_HEADER = re.compile(r"프롬프트 판: ([0-9]+)")
_SEPARATOR = "---"
# 열을 설명하는 줄: "- `이름`, `이름` (형): 설명". 쌍점 앞부분에서 이름과 형을 읽는다.
_COLUMN_LINE = re.compile(r"- (?P<names>`[a-z0-9_]+`(?:, `[a-z0-9_]+`)*) \((?P<type>[a-z ]+)\): ")
_HEADING = re.compile(r"(#+) (.+)")


class PromptFormatError(ValueError):
    """system_prompt.md의 머리(판 번호 줄과 구분 줄)가 정한 모양이 아니다."""


@dataclass(frozen=True)
class SystemPrompt:
    version: int
    body: str

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.body.encode("utf-8")).hexdigest()


def parse_prompt(text: str) -> SystemPrompt:
    """파일 글에서 판 번호와 본문을 가른다. 줄 끝은 \\n으로 맞춘다(Windows에서 받은 파일도 같은 해시가 나오게)."""
    lines = text.replace("\r\n", "\n").split("\n")
    header = _HEADER.fullmatch(lines[0].strip()) if lines else None
    if header is None or len(lines) < 3 or lines[1].strip() != _SEPARATOR:
        raise PromptFormatError(f"{PROMPT_FILE}의 첫 줄은 '프롬프트 판: N', 둘째 줄은 '{_SEPARATOR}'여야 합니다")
    body = "\n".join(lines[2:]).strip()
    if not body:
        raise PromptFormatError(f"{PROMPT_FILE}에 본문이 없습니다")
    return SystemPrompt(version=int(header.group(1)), body=body)


@cache
def load_prompt() -> SystemPrompt:
    return parse_prompt(files("real_estate_qa_agent").joinpath(PROMPT_FILE).read_text(encoding="utf-8"))


def documented_columns(body: str) -> dict[str, dict[str, str]]:
    """본문이 설명하는 열을 {제목: {열 이름: 형}}으로 돌려준다. 열 설명 줄이 없는 제목은 넣지 않는다."""
    found: dict[str, dict[str, str]] = {}
    section: str | None = None
    for line in body.split("\n"):
        heading = _HEADING.fullmatch(line)
        if heading is not None:
            section = heading.group(2).strip()
            continue
        column = _COLUMN_LINE.match(line)
        if column is None or section is None:
            continue
        for name in re.findall(r"`([a-z0-9_]+)`", column.group("names")):
            found.setdefault(section, {})[name] = column.group("type")
    return found
