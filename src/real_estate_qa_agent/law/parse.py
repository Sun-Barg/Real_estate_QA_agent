"""법제처 응답(XML)을 읽는다. 네트워크와 파일은 모른다.

사양은 법제처의 OPEN API 가이드(2027-01-02에 다시 확인)이고, 가이드에 없는 것은 2026-12-23에 받은 주택임대차보호법의 목록과
본문에서 본 대로 따른다. 가정과 다른 응답은 넘겨짚지 않고 DataFormatError로 알린다.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import date

from ..errors import ApiError, DataFormatError

# 인증키나 IP가 등록한 것과 다를 때 오는 글. 200으로 오고 뿌리 태그가 무엇인지는 모르므로 글에서 찾는다.
_REFUSED = "사용자 정보 검증에 실패"
_LAW_ID = re.compile(r"[0-9]{6}")
_DATE = re.compile(r"[0-9]{8}")


@dataclass(frozen=True)
class ListedLaw:
    """목록의 한 줄. 본문을 받을 때 mst와 effective_on을 쓰고, 나머지는 받은 본문이 이 법령이 맞는지 견줄 때 쓴다."""

    law_id: str  # 법령ID. 개정되어도 바뀌지 않는다
    mst: str  # 법령일련번호. 개정될 때마다 바뀐다
    name: str
    kind: str  # 법률, 대통령령, 국토교통부령
    promulgated_on: date
    promulgation_no: str  # 앞의 0은 뗀다
    effective_on: date
    in_force: bool  # 현행연혁코드가 '현행'인지. 나머지는 연혁과 시행예정이다


def parse_list(body: bytes) -> tuple[ListedLaw, ...]:
    """목록 조회(lawSearch.do)의 응답. 찾은 줄이 한 쪽에 다 들어 있지 않으면 DataFormatError를 낸다."""
    root = _root(body, "LawSearch")
    code = _required(root, "resultCode")
    if code != "00":
        raise ApiError(code, root.findtext("resultMsg") or "")
    rows = tuple(_listed(item) for item in root.findall("law"))
    total = _required(root, "totalCnt")
    if total != str(len(rows)):
        raise DataFormatError(f"찾은 법령은 {total}건이라는데 응답에는 {len(rows)}건이 들어 있습니다")
    return rows


def _listed(item: ET.Element) -> ListedLaw:
    law_id = _required(item, "법령ID")
    if not _LAW_ID.fullmatch(law_id):
        raise DataFormatError(f"법령ID가 숫자 6자리가 아닙니다: {law_id!r}")
    return ListedLaw(
        law_id=law_id,
        mst=_required(item, "법령일련번호"),
        name=_required(item, "법령명한글"),
        kind=_required(item, "법령구분명"),
        promulgated_on=_date(item, "공포일자"),
        promulgation_no=_required(item, "공포번호").lstrip("0"),
        effective_on=_date(item, "시행일자"),
        in_force=_required(item, "현행연혁코드") == "현행",
    )


def check_body(body: bytes, law: ListedLaw) -> None:
    """본문 조회(lawService.do)의 응답이 목록에서 고른 그 법령의 그 판인지 본다."""
    root = _root(body, "법령")
    info = root.find("기본정보")
    if info is None:
        raise DataFormatError("응답에 <기본정보>가 없습니다")
    found = (
        _required(info, "법령ID"),
        _required(info, "법령명_한글"),
        _date(info, "공포일자"),
        _required(info, "공포번호").lstrip("0"),
        _date(info, "시행일자"),
    )
    asked = (law.law_id, law.name, law.promulgated_on, law.promulgation_no, law.effective_on)
    if found != asked:
        raise DataFormatError(f"다른 법령이나 다른 판의 본문이 왔습니다: {_shown(found)}. 청한 것: {_shown(asked)}")
    if root.find("조문/조문단위") is None:
        raise DataFormatError("응답에 조문이 하나도 없습니다")


def _shown(values: tuple[object, ...]) -> str:
    return " ".join(map(str, values))


def _root(body: bytes, tag: str) -> ET.Element:
    if _REFUSED.encode() in body:
        raise ApiError(
            "인증 실패",
            "법제처가 인증키를 받아 주지 않았습니다. .env의 LAW_GO_KR_OC와, OPEN API 신청에 등록한 IP나 도메인이 "
            "지금 쓰는 PC의 것과 같은지 확인하세요",
        )
    try:
        root = ET.fromstring(body)
    except ET.ParseError as exc:
        raise DataFormatError(f"XML로 읽을 수 없는 응답입니다: {exc}") from None
    if root.tag != tag:
        raise DataFormatError(f"처음 보는 응답 모양입니다: <{root.tag}>")
    return root


def _required(parent: ET.Element, tag: str) -> str:
    value = (parent.findtext(tag) or "").strip()
    if not value:
        raise DataFormatError(f"<{parent.tag}>에 <{tag}>가 없거나 비어 있습니다")
    return value


def _date(parent: ET.Element, tag: str) -> date:
    value = _required(parent, tag)
    try:
        if not _DATE.fullmatch(value):
            raise ValueError
        return date(int(value[:4]), int(value[4:6]), int(value[6:]))
    except ValueError:
        raise DataFormatError(f"<{tag}>가 YYYYMMDD 모양의 날짜가 아닙니다: {value!r}") from None
