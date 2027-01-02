"""응답 XML 읽기 시험. 기준은 기술문서의 응답 메시지 명세와 예제다."""

from __future__ import annotations

import dataclasses
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from fakes import gateway_error, make_item, make_page

from real_estate_qa_agent.cache import UnitKey
from real_estate_qa_agent.errors import ApiError, ApiLimitError, DataFormatError
from real_estate_qa_agent.parse import (
    KNOWN_TAGS,
    TRADE_COLUMNS,
    Trade,
    item_to_trade,
    parse_envelope,
    unknown_tags,
)

FIXTURES = Path(__file__).parent / "fixtures"
UNIT = UnitKey("11110", "202407")


def only_trade(page: bytes, key: UnitKey = UNIT) -> Trade:
    envelope = parse_envelope(page)
    assert len(envelope.items) == 1
    return item_to_trade(envelope.items[0], key, 1)


def test_known_tags_match_tech_doc_count() -> None:
    # 기술문서의 거래 항목은 32개다. 하나라도 빠지거나 더해지면 여기서 드러난다.
    assert len(KNOWN_TAGS) == 32
    assert len(make_item()) == 32
    assert set(make_item()) == KNOWN_TAGS


def test_example_page_in_tech_doc_shape() -> None:
    envelope = parse_envelope((FIXTURES / "page_example.xml").read_bytes())
    assert envelope.result_code == "000"
    assert (envelope.page_no, envelope.num_of_rows, envelope.total_count) == (1, 1, 40)

    trade = item_to_trade(envelope.items[0], UNIT, 1)
    assert trade.lawd_cd == "11110"
    assert trade.deal_date == date(2024, 7, 23)
    assert trade.deal_amount_manwon == 12000  # "12,000" 만원
    assert trade.exclu_use_ar == Decimal("17.811")
    assert trade.floor == 10
    assert trade.build_year == 2010
    assert trade.bonbun == "0001"  # 앞자리 0을 지킨다
    assert trade.road_nm_bonbun == "00028"
    assert trade.apt_seq == "11110-0001"


def test_single_space_means_empty() -> None:
    trade = only_trade(make_page([make_item()]))
    # 기술문서: 빈 값은 공백 한 칸으로 온다
    assert trade.cdeal_type is None
    assert trade.cdeal_day is None
    assert trade.rgst_date is None


def test_missing_optional_tag_is_none() -> None:
    trade = only_trade(make_page([make_item(floor=None, excluUseAr=None, buildYear=None)]))
    assert (trade.floor, trade.exclu_use_ar, trade.build_year) == (None, None, None)


def test_apt_dong_is_not_kept() -> None:
    # 결정 2: aptDong(아파트 동)은 DB에 넣지 않는다
    trade = only_trade(make_page([make_item(aptDong="101동")]))
    assert not any("dong" in name for name in TRADE_COLUMNS)
    assert "101동" not in trade.as_row()


def test_cancelled_trade_keeps_mark() -> None:
    trade = only_trade(make_page([make_item(cdealType="O", cdealDay="24.08.01")]))
    assert trade.cdeal_type == "O"
    assert trade.cdeal_day == date(2024, 8, 1)


@pytest.mark.parametrize(
    "text,expected",
    [("24.09.30", date(2024, 9, 30)), ("00.01.01", date(2000, 1, 1)), ("99.12.31", date(2099, 12, 31))],
)
def test_two_digit_year_is_read_as_2000s(text: str, expected: date) -> None:
    # 전체 적재(2026-12-19)에서 등기일자와 해제사유발생일은 모두 YY.MM.DD였다
    assert only_trade(make_page([make_item(rgstDate=text)])).rgst_date == expected


@pytest.mark.parametrize("tag", ["cdealDay", "rgstDate"])
@pytest.mark.parametrize(
    "text",
    [
        "2024-09-30",
        "24.9.30",
        "24/09/30",
        "240930",
        "24.09.30.",
        "\uff12\uff14.\uff10\uff19.\uff13\uff10",
        "24.02.30",
        "24.13.01",
    ],
)
def test_other_date_shapes_stop_unit(tag: str, text: str) -> None:
    # 모양이 다르거나(전각 숫자 포함) 없는 날짜면 그 단위를 넣지 않는다
    with pytest.raises(DataFormatError, match=tag):
        only_trade(make_page([make_item(**{tag: text})]))


def test_unknown_cancel_value_stops_unit() -> None:
    with pytest.raises(DataFormatError, match="cdealType"):
        only_trade(make_page([make_item(cdealType="Y")]))


@pytest.mark.parametrize("tag", ["aptSeq", "aptNm", "umdNm", "umdCd", "dealAmount", "dealDay", "sggCd"])
def test_blank_required_field_stops_unit(tag: str) -> None:
    with pytest.raises(DataFormatError, match=tag):
        only_trade(make_page([make_item(**{tag: " "})]))


def test_sgg_cd_must_match_requested_region() -> None:
    with pytest.raises(DataFormatError, match="sggCd"):
        only_trade(make_page([make_item(sggCd="11140")]))


def test_deal_month_must_match_requested_month() -> None:
    with pytest.raises(DataFormatError, match="계약월"):
        only_trade(make_page([make_item(dealMonth="8")]))


def test_impossible_date_stops_unit() -> None:
    with pytest.raises(DataFormatError, match="날짜"):
        only_trade(make_page([make_item(dealDay="32")]))


@pytest.mark.parametrize("amount", ["12,0x0", "0", "-5"])
def test_bad_amount_stops_unit(amount: str) -> None:
    with pytest.raises(DataFormatError, match="거래금액"):
        only_trade(make_page([make_item(dealAmount=amount)]))


def test_amount_with_spaces_and_commas() -> None:
    assert only_trade(make_page([make_item(dealAmount="  135,500")])).deal_amount_manwon == 135500


def test_negative_floor_is_kept() -> None:
    assert only_trade(make_page([make_item(floor="-1")])).floor == -1


def test_bad_number_names_the_tag() -> None:
    with pytest.raises(DataFormatError, match="excluUseAr"):
        only_trade(make_page([make_item(excluUseAr="NaN")]))


def test_error_in_header_raises_api_error() -> None:
    with pytest.raises(ApiError) as caught:
        parse_envelope(make_page([], result_code="10", result_msg="INVALID_REQUEST_PARAMETER_ERROR"))
    assert caught.value.code == "10"
    assert not isinstance(caught.value, ApiLimitError)


@pytest.mark.parametrize("code", ["22", "23"])
def test_limit_codes_raise_limit_error(code: str) -> None:
    with pytest.raises(ApiLimitError):
        parse_envelope(make_page([], result_code=code, result_msg="LIMITED"))
    with pytest.raises(ApiLimitError):
        parse_envelope(gateway_error(code, "LIMITED_NUMBER_OF_SERVICE_REQUESTS_EXCEEDS_ERROR"))


def test_gateway_key_error_is_api_error() -> None:
    with pytest.raises(ApiError) as caught:
        parse_envelope(gateway_error("30", "SERVICE_KEY_IS_NOT_REGISTERED_ERROR", "가짜 설명: 등록되지 않은 키"))
    assert caught.value.code == "30"
    assert caught.value.message == "가짜 설명: 등록되지 않은 키"  # 사람이 읽는 설명(returnAuthMsg)을 보인다
    assert not isinstance(caught.value, ApiLimitError)


def test_old_style_ok_code_is_accepted() -> None:
    assert parse_envelope(make_page([make_item()], result_code="00")).total_count == 1


@pytest.mark.parametrize("body", [b"", b"Unauthorized", b"<html><body>error</body></html>"])
def test_unexpected_body_is_format_error(body: bytes) -> None:
    with pytest.raises(DataFormatError):
        parse_envelope(body)


@pytest.mark.parametrize("total", ["", "<totalCount> </totalCount>"])
def test_page_without_a_total_count_is_format_error(total: str) -> None:
    """전체 건수는 몇 쪽을 더 받을지와 다 받았는지를 정하는 값이다. 없으면 0건으로 보지 않고 멈춘다."""
    body = make_page([make_item()]).replace(b"<totalCount>1</totalCount>", total.encode())
    with pytest.raises(DataFormatError, match="<totalCount>가 없습니다"):
        parse_envelope(body)


def test_total_count_must_be_a_number() -> None:
    body = make_page([make_item()]).replace(b"<totalCount>1</totalCount>", b"<totalCount>many</totalCount>")
    with pytest.raises(DataFormatError, match="<totalCount> 값 'many'"):
        parse_envelope(body)


def test_empty_items() -> None:
    envelope = parse_envelope(make_page([], total_count=0))
    assert envelope.items == ()
    assert envelope.total_count == 0


def test_unknown_tags_are_reported() -> None:
    envelope = parse_envelope(make_page([make_item(newField="x")]))
    assert unknown_tags(envelope.items) == {"newField"}
    item_to_trade(envelope.items[0], UNIT, 1)  # 넣는 것은 막지 않는다


def test_trade_columns_follow_dataclass() -> None:
    assert TRADE_COLUMNS == tuple(f.name for f in dataclasses.fields(Trade))
    assert len(TRADE_COLUMNS) == 30
