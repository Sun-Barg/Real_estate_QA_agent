"""API 응답 XML 읽기.

기준 문서: 「아파트 매매 실거래가 상세자료 기술문서」(공공데이터포털, 문서 저장일 2026-07-10)의
'응답 메시지 명세'와 '요청/응답 메시지 예제'. 응답은 XML뿐이고 빈 값은 공백 한 칸으로 온다.

기술문서에 없어 이 코드가 세운 가정. 2026-12-19 전체 적재(서울 25개 구, 계약월 2020-01 ~ 2026-10)에서
관문 오류의 모양만 빼고 모두 맞았다. 관문 오류는 2026-12-21에 일부러 틀린 키로 한 번 받아 봤다
(docs/design_v0.1.md 변경 기록).
- 정상 결과코드는 '000'이다. 다른 공공데이터 API가 쓰는 '00'도 정상으로 본다.
- 공공데이터포털 관문이 내는 오류는 <OpenAPI_ServiceResponse> 모양으로 온다. 등록되지 않은 키(30)는
  이 모양에 HTTP 403으로 왔다. 한도 초과(22)는 받아 본 적이 없고, 같은 모양으로 온다고 가정한다.
- 해제여부(cdealType)는 해제된 거래에 'O', 아니면 빈 값이다. 다른 값이 오면 그 단위를 넣지 않는다.
- 해제사유발생일(cdealDay)과 등기일자(rgstDate)는 'YY.MM.DD' 모양이고, 연도 두 자리는 2000년대로 읽는다.
  다른 모양이거나 없는 날짜면 그 단위를 넣지 않는다.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterable
from dataclasses import astuple, dataclass, fields
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from .cache import UnitKey
from .errors import ApiError, ApiLimitError, DataFormatError

OK_CODES = frozenset({"000", "00"})
LIMIT_CODES = frozenset({"22", "23"})  # 22 하루 한도 초과, 23 초당 한도 초과
CANCELLED_MARK = "O"


@dataclass(frozen=True)
class Envelope:
    """응답 한 쪽의 머리와 항목들."""

    result_code: str
    result_msg: str
    page_no: int | None
    num_of_rows: int | None
    total_count: int
    items: tuple[ET.Element, ...]


@dataclass(frozen=True)
class Trade:
    """apt_trade 표의 한 행. 필드 순서가 곧 INSERT의 열 순서다(schema.sql과 같아야 한다)."""

    lawd_cd: str
    deal_ym: str
    umd_cd: str
    umd_nm: str
    land_cd: str | None
    bonbun: str | None
    bubun: str | None
    jibun: str | None
    road_nm: str | None
    road_nm_sgg_cd: str | None
    road_nm_cd: str | None
    road_nm_seq: str | None
    road_nmb_cd: str | None
    road_nm_bonbun: str | None
    road_nm_bubun: str | None
    apt_seq: str
    apt_nm: str
    deal_date: date
    deal_amount_manwon: int
    exclu_use_ar: Decimal | None
    floor: int | None
    build_year: int | None
    dealing_gbn: str | None
    estate_agent_sgg_nm: str | None
    rgst_date: date | None
    cdeal_type: str | None
    cdeal_day: date | None
    sler_gbn: str | None
    buyer_gbn: str | None
    land_leasehold_gbn: str | None

    def as_row(self) -> tuple[Any, ...]:
        return astuple(self)


TRADE_COLUMNS: tuple[str, ...] = tuple(f.name for f in fields(Trade))


def _as_str(value: str) -> str:
    return value


def _as_int(value: str) -> int:
    return int(value)


def _as_decimal(value: str) -> Decimal:
    number = Decimal(value)
    if not number.is_finite():
        raise ValueError(value)
    return number


_YYMMDD = re.compile(r"([0-9]{2})\.([0-9]{2})\.([0-9]{2})")


def _as_yymmdd(value: str) -> date:
    """'24.08.01' → date(2024, 8, 1). 다른 모양이거나 없는 날짜면 ValueError."""
    match = _YYMMDD.fullmatch(value)
    if match is None:
        raise ValueError(value)
    year, month, day = (int(part) for part in match.groups())
    return date(2000 + year, month, day)


# 그대로 옮기는 항목: (XML 항목, Trade 필드, 변환, 필수). 순서는 기술문서의 응답 메시지 명세를 따른다.
_SIMPLE_FIELDS: tuple[tuple[str, str, Callable[[str], Any], bool], ...] = (
    ("umdCd", "umd_cd", _as_str, True),  # 법정동읍면동코드
    ("landCd", "land_cd", _as_str, False),  # 법정동지번코드
    ("bonbun", "bonbun", _as_str, False),  # 법정동본번코드. 앞자리 0을 지키려고 글자로 둔다.
    ("bubun", "bubun", _as_str, False),  # 법정동부번코드
    ("roadNm", "road_nm", _as_str, False),  # 도로명
    ("roadNmSggCd", "road_nm_sgg_cd", _as_str, False),  # 도로명시군구코드
    ("roadNmCd", "road_nm_cd", _as_str, False),  # 도로명코드
    ("roadNmSeq", "road_nm_seq", _as_str, False),  # 도로명일련번호코드
    ("roadNmbCd", "road_nmb_cd", _as_str, False),  # 도로명지상지하코드
    ("roadNmBonbun", "road_nm_bonbun", _as_str, False),  # 도로명건물본번호코드
    ("roadNmBubun", "road_nm_bubun", _as_str, False),  # 도로명건물부번호코드
    ("umdNm", "umd_nm", _as_str, True),  # 법정동
    ("aptNm", "apt_nm", _as_str, True),  # 단지명
    ("jibun", "jibun", _as_str, False),  # 지번
    ("excluUseAr", "exclu_use_ar", _as_decimal, False),  # 전용면적(㎡)
    ("floor", "floor", _as_int, False),  # 층. 지하는 음수로 올 수 있다.
    ("buildYear", "build_year", _as_int, False),  # 건축년도
    ("aptSeq", "apt_seq", _as_str, True),  # 단지 일련번호. 거래 번호가 아니다.
    ("cdealType", "cdeal_type", _as_str, False),  # 해제여부
    ("cdealDay", "cdeal_day", _as_yymmdd, False),  # 해제사유발생일. 'YY.MM.DD'
    ("dealingGbn", "dealing_gbn", _as_str, False),  # 거래유형
    ("estateAgentSggNm", "estate_agent_sgg_nm", _as_str, False),  # 중개사소재지
    ("rgstDate", "rgst_date", _as_yymmdd, False),  # 등기일자. 'YY.MM.DD'
    ("slerGbn", "sler_gbn", _as_str, False),  # 매도자
    ("buyerGbn", "buyer_gbn", _as_str, False),  # 매수자
    ("landLeaseholdGbn", "land_leasehold_gbn", _as_str, False),  # 토지임대부 아파트 여부
)
# 따로 다루는 항목: sggCd는 요청한 지역코드와 같은지 보고 lawd_cd로 둔다.
# dealYear·dealMonth·dealDay는 deal_date 하나로, dealAmount는 만원 단위 정수로 바꾼다.
_SPECIAL_TAGS = ("sggCd", "dealYear", "dealMonth", "dealDay", "dealAmount")
# 넣지 않는 항목: aptDong(아파트 동). 결정 2.
DROPPED_TAGS = ("aptDong",)

KNOWN_TAGS = frozenset(tag for tag, *_ in _SIMPLE_FIELDS) | frozenset(_SPECIAL_TAGS) | frozenset(DROPPED_TAGS)


def _text(element: ET.Element | None) -> str | None:
    """항목의 글자. 없거나 공백뿐이면 None."""
    if element is None or element.text is None:
        return None
    value = element.text.strip()
    return value or None


def _api_error(code: str | None, message: str) -> ApiError:
    error_class = ApiLimitError if code in LIMIT_CODES else ApiError
    return error_class(code, message or "API가 오류를 돌려주었습니다")


def _optional_int(parent: ET.Element, tag: str) -> int | None:
    value = _text(parent.find(tag))
    if value is None:
        return None
    try:
        return int(value)
    except ValueError:
        raise DataFormatError(f"<{tag}> 값 {value!r}이 숫자가 아닙니다") from None


def parse_envelope(body: bytes) -> Envelope:
    """응답 한 쪽을 읽는다. API 오류 응답이면 ApiError(한도면 ApiLimitError)를 낸다."""
    try:
        root = ET.fromstring(body)
    except ET.ParseError as exc:
        raise DataFormatError(f"XML로 읽을 수 없는 응답입니다: {exc}") from None

    if root.tag == "OpenAPI_ServiceResponse":
        header = root.find("cmmMsgHeader")
        code = _text(header.find("returnReasonCode")) if header is not None else None
        message = ""
        if header is not None:
            message = _text(header.find("returnAuthMsg")) or _text(header.find("errMsg")) or ""
        raise _api_error(code, message)

    if root.tag != "response":
        raise DataFormatError(f"처음 보는 응답 모양입니다: <{root.tag}>")

    code = _text(root.find("header/resultCode"))
    message = _text(root.find("header/resultMsg")) or ""
    if code not in OK_CODES:
        raise _api_error(code, message)

    body_element = root.find("body")
    if body_element is None:
        raise DataFormatError("응답에 <body>가 없습니다")
    total_count = _optional_int(body_element, "totalCount")
    if total_count is None:
        raise DataFormatError("응답에 <totalCount>가 없습니다")
    items_element = body_element.find("items")
    items = tuple(items_element.findall("item")) if items_element is not None else ()
    return Envelope(
        result_code=code,
        result_msg=message,
        page_no=_optional_int(body_element, "pageNo"),
        num_of_rows=_optional_int(body_element, "numOfRows"),
        total_count=total_count,
        items=items,
    )


def item_to_trade(item: ET.Element, key: UnitKey, index: int) -> Trade:
    """<item> 하나를 Trade로 바꾼다. index는 오류 메시지에 쓰는 순번(1부터)."""
    where = f"{key} {index}번째 항목"

    def required(tag: str) -> str:
        value = _text(item.find(tag))
        if value is None:
            raise DataFormatError(f"{where}: 필수 항목 <{tag}>가 비어 있습니다")
        return value

    sgg_cd = required("sggCd")
    if sgg_cd != key.lawd_cd:
        raise DataFormatError(f"{where}: sggCd {sgg_cd!r}가 요청한 지역코드 {key.lawd_cd!r}와 다릅니다")

    try:
        deal_date = date(int(required("dealYear")), int(required("dealMonth")), int(required("dealDay")))
    except ValueError:
        raise DataFormatError(f"{where}: 계약일(dealYear·dealMonth·dealDay)을 날짜로 읽지 못했습니다") from None
    if f"{deal_date.year:04d}{deal_date.month:02d}" != key.deal_ym:
        raise DataFormatError(f"{where}: 계약일 {deal_date}이 요청한 계약월 {key.deal_ym}에 들지 않습니다")

    amount_text = required("dealAmount")
    try:
        amount = int(amount_text.replace(",", "").strip())
    except ValueError:
        raise DataFormatError(f"{where}: 거래금액 {amount_text!r}을 읽지 못했습니다") from None
    if amount <= 0:
        raise DataFormatError(f"{where}: 거래금액이 0 이하입니다({amount_text!r})")

    values: dict[str, Any] = {
        "lawd_cd": key.lawd_cd,
        "deal_ym": key.deal_ym,
        "deal_date": deal_date,
        "deal_amount_manwon": amount,
    }
    for tag, name, convert, is_required in _SIMPLE_FIELDS:
        text = required(tag) if is_required else _text(item.find(tag))
        if text is None:
            values[name] = None
            continue
        try:
            values[name] = convert(text)
        except (ValueError, InvalidOperation):
            raise DataFormatError(f"{where}: <{tag}> 값 {text!r}을 읽지 못했습니다") from None

    if values["cdeal_type"] not in (None, CANCELLED_MARK):
        raise DataFormatError(
            f"{where}: 처음 보는 해제여부(cdealType) 값 {values['cdeal_type']!r}입니다. "
            "값의 뜻을 확인한 뒤 parse.py와 schema.sql을 함께 고쳐야 합니다"
        )
    return Trade(**values)


def unknown_tags(items: Iterable[ET.Element]) -> set[str]:
    """기술문서에 없는 항목 이름. 넣지는 않고 적재 요약에서 알린다."""
    found: set[str] = set()
    for item in items:
        found.update(child.tag for child in item if child.tag not in KNOWN_TAGS)
    return found
