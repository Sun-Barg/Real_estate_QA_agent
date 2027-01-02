"""받을 법령을 정한다: 목록 파일(laws.txt)의 이름과, 법제처의 목록에서 그 이름으로 고르는 줄."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date
from importlib.resources import files

from ..errors import DataFormatError, IngestError
from .parse import ListedLaw

LAWS_FILE = "laws.txt"
# 법률의 이름 뒤에 이것을 붙인 이름의 법령도 함께 받는다.
SUBORDINATE_SUFFIXES = (" 시행령", " 시행규칙")


def read_names(text: str | None = None) -> list[str]:
    """목록 파일에 적힌 법령의 이름. '#'으로 시작하는 줄과 빈 줄은 건너뛴다."""
    if text is None:
        text = files(__package__).joinpath(LAWS_FILE).read_text(encoding="utf-8")
    names = [line for line in map(str.strip, text.splitlines()) if line and not line.startswith("#")]
    repeated = sorted({name for name in names if names.count(name) > 1})
    if repeated:
        raise IngestError(f"{LAWS_FILE}에 같은 이름이 두 번 있습니다: {', '.join(repeated)}")
    needless = [name + suffix for name in names for suffix in SUBORDINATE_SUFFIXES if name + suffix in names]
    if needless:
        raise IngestError(f"{LAWS_FILE}에서 빼세요. 법률의 이름을 적으면 함께 받습니다: {', '.join(needless)}")
    return names


def pick(rows: Iterable[ListedLaw], name: str, on: date) -> list[ListedLaw]:
    """목록의 줄에서 이름이 name인 법령과 그 시행령, 시행규칙을 고른다. on은 목록을 받은 날이다.

    이름이 똑같고, 현행이고, on까지 시행된 줄만 본다. 그런 줄이 여럿이면 시행일자가 가장 늦은 것을 고른다. 시행령과 시행규칙은
    없을 수 있다. name 자체가 없거나 하나를 고를 수 없으면 DataFormatError를 낸다.
    """
    rows = list(rows)
    picked = []
    for wanted in (name, *(name + suffix for suffix in SUBORDINATE_SUFFIXES)):
        same = sorted(
            (row for row in rows if row.name == wanted and row.in_force and row.effective_on <= on),
            key=lambda row: row.effective_on,
        )
        if len(same) > 1 and same[-1].effective_on == same[-2].effective_on:
            raise DataFormatError(f"시행일자가 같은 현행 「{wanted}」이 둘 이상이라 고를 수 없습니다")
        picked += same[-1:]
    if not picked or picked[0].name != name:
        near = ", ".join(f"「{row.name}」" for row in rows[:10]) or "없음"
        raise DataFormatError(f"이름이 똑같은 현행 법령을 찾지 못했습니다. 찾은 것: {near}")
    return picked
