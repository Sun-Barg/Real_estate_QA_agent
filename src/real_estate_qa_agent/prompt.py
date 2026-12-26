"""시스템 프롬프트 글(prompts/system_prompt_v<판>.md) 읽기(v0.2 결정 4, v0.3에서 판마다 파일을 따로 둠).

모델이 보는 스키마 설명은 DB에서 읽어 만들지 않고, 저장소의 글 파일 하나를 그대로 보낸다. 사람이 쓴 설명
(단위, 값이 있는 기간, 단지명이 유일하지 않다는 것)이 답을 좌우하고, 평가 조건으로 "어느 글을 보냈는지"를
적으려면 글이 고정되어 있어야 하기 때문이다. 요청마다 글자가 같아야 프롬프트 캐시도 맞는다.

판마다 파일이 하나다. 파일의 첫 줄은 '프롬프트 판: N', 둘째 줄은 '---'이고 그 아래가 모델에게 보내는 본문이다.
N은 파일 이름의 번호와 같아야 한다.

- 판을 고르지 않으면 번호가 가장 큰 판을 읽는다. 옛 판은 지우지 않고 둔다. 고친 판과 고치기 전의 판을 같은
  커밋에서 같은 문항으로 견주려는 것이다(v0.3). 평가 실행은 `evaluate run --prompt-version N`으로 고른다.
- 본문을 고칠 때는 가장 새 판의 파일을 다음 번호의 이름으로 복사해 고친다. 실행 기록에 쓰인 판의 파일은 고치지
  않는다.
- 판 번호와 본문의 SHA-256을 실행 기록에 함께 남긴다. 파일마다 본문의 해시가 tests/test_prompt.py에 적힌 것과
  같은지 테스트가 확인한다. 판 1 ~ 3의 글은 v0.2에서 쓴 그대로다(파일이 하나이던 때의 이력에서 꺼냈다).
- 본문이 설명하는 열이 DB의 열과 같은지(이름, 형)는 판마다 테스트가 확인한다. 있는 판은 모두 골라 돌릴 수
  있어서다. 그 확인에 쓰는 것이 documented_columns()다.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from functools import cache
from importlib.resources import files
from importlib.resources.abc import Traversable

PROMPTS_DIR = "prompts"
# 판 번호는 1부터이고 앞에 0을 붙이지 않는다. 그래야 번호 하나에 파일 이름이 하나다.
_FILE_NAME = re.compile(r"system_prompt_v([1-9][0-9]*)\.md")
_HEADER = re.compile(r"프롬프트 판: ([0-9]+)")
_SEPARATOR = "---"
# 열을 설명하는 줄: "- `이름`, `이름` (형): 설명". 쌍점 앞부분에서 이름과 형을 읽는다.
_COLUMN_LINE = re.compile(r"- (?P<names>`[a-z0-9_]+`(?:, `[a-z0-9_]+`)*) \((?P<type>[a-z ]+)\): ")
_HEADING = re.compile(r"(#+) (.+)")


class PromptFormatError(ValueError):
    """프롬프트 파일의 머리(판 번호 줄과 구분 줄)가 정한 모양이 아니거나, 판 번호가 파일 이름과 다르다."""


class PromptVersionError(LookupError):
    """고른 판의 글이 저장소에 없다."""


@dataclass(frozen=True)
class SystemPrompt:
    version: int
    body: str

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.body.encode("utf-8")).hexdigest()


def prompt_file(version: int) -> str:
    """판 version의 파일 이름."""
    return f"system_prompt_v{version}.md"


def parse_prompt(text: str, name: str = "프롬프트 파일") -> SystemPrompt:
    """파일 글에서 판 번호와 본문을 가른다. 줄 끝은 \\n으로 맞춘다(Windows에서 받은 파일도 같은 해시가 나오게).

    name은 오류 글에 적을 파일 이름이다.
    """
    lines = text.replace("\r\n", "\n").split("\n")
    header = _HEADER.fullmatch(lines[0].strip()) if lines else None
    if header is None or len(lines) < 3 or lines[1].strip() != _SEPARATOR:
        raise PromptFormatError(f"{name}의 첫 줄은 '프롬프트 판: N', 둘째 줄은 '{_SEPARATOR}'여야 합니다")
    body = "\n".join(lines[2:]).strip()
    if not body:
        raise PromptFormatError(f"{name}에 본문이 없습니다")
    return SystemPrompt(version=int(header.group(1)), body=body)


def versions_in(folder: Traversable) -> tuple[int, ...]:
    """folder에 글이 있는 판 번호, 작은 것부터. 이름이 정한 모양이 아닌 파일은 세지 않는다."""
    found = (_FILE_NAME.fullmatch(entry.name) for entry in folder.iterdir())
    return tuple(sorted(int(match.group(1)) for match in found if match is not None))


def read_version(folder: Traversable, version: int) -> SystemPrompt:
    """folder에서 판 version의 글을 읽는다. 파일에 적힌 판 번호가 이름의 번호와 다르면 멈춘다."""
    versions = versions_in(folder)
    if version not in versions:
        kept = ", ".join(str(number) for number in versions) or "없음"
        raise PromptVersionError(f"시스템 프롬프트 판 {version}의 글이 없습니다. 있는 판: {kept}")
    name = prompt_file(version)
    prompt = parse_prompt(folder.joinpath(name).read_text(encoding="utf-8"), name)
    if prompt.version != version:
        raise PromptFormatError(
            f"{name}의 첫 줄에 적힌 판 번호가 {prompt.version}입니다. 파일 이름의 번호와 같아야 합니다"
        )
    return prompt


def _package_prompts() -> Traversable:
    return files("real_estate_qa_agent").joinpath(PROMPTS_DIR)


def available_versions() -> tuple[int, ...]:
    """저장소에 글이 있는 판 번호, 작은 것부터."""
    return versions_in(_package_prompts())


@cache
def load_prompt(version: int | None = None) -> SystemPrompt:
    """판 version의 시스템 프롬프트. 고르지 않으면 번호가 가장 큰 판이다."""
    folder = _package_prompts()
    if version is None:
        versions = versions_in(folder)
        if not versions:
            raise PromptVersionError(f"{PROMPTS_DIR}/에 시스템 프롬프트 파일이 없습니다")
        version = versions[-1]
    return read_version(folder, version)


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
