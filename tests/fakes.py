"""테스트용 가짜 응답, 가짜 단위, 가짜 시계.

XML의 단지명, 번지, 금액 등은 모두 가짜 값이다(결정 9). 모양만 기술문서 예제를 따른다.
"""

from __future__ import annotations

from datetime import UTC, datetime
from xml.sax.saxutils import escape

from real_estate_qa_agent.cache import CachedUnit, UnitKey, UnitMeta
from real_estate_qa_agent.parse import Trade, item_to_trade, parse_envelope

FAKE_KEY = "FAKE+KEY/for=tests"  # 가짜 키. '+', '/', '='로 URL 인코딩을 시험한다.
FAKE_LAW_KEY = "FAKE-LAW-KEY-for-tests"  # 가짜 법제처 인증값(OC)
FAKE_MODEL_KEY = "FAKE-MODEL-KEY-for-tests"  # 가짜 모델 API 키. 실제 키의 모양을 따르지 않는다.
FAKE_OTHER_MODEL_KEY = "FAKE-OTHER-PROJECT-KEY-for-tests"  # 다른 과제가 터미널에 넣어 둔 키 노릇을 하는 가짜 값
FAKE_DOTENV_MODEL_KEY = "FAKE-DOTENV-MODEL-KEY-for-tests"  # .env에 적힌 키 노릇을 하는 가짜 값
FAKE_DB_PASSWORD = "FAKE-DB-PASSWORD-for-tests"  # 설정 읽기 시험에만 쓴다. 이 값으로 DB에 접속하지 않는다.
FAKE_AGENT_PASSWORD = "FAKE-AGENT-PASSWORD-for-tests"
FAKE_QUOTED_SECRET = 'FAKE"QUOTED\\SECRET-for-tests'  # 따옴표와 역슬래시가 들어 JSON 글에서 모양이 달라지는 비밀 값
FAKE_SPACED_SECRET = "FAKE SPACED SECRET-for-tests"  # 빈칸이 들어 URL에서 모양이 달라지는 비밀 값


def make_item(**overrides: str | None) -> dict[str, str | None]:
    """기술문서 예제와 같은 32개 항목을 가진 가짜 거래 하나. 값에 None을 주면 그 항목을 뺀다."""
    item: dict[str, str | None] = {
        "aptDong": " ",
        "aptNm": "가상단지",
        "aptSeq": "11110-0001",
        "bonbun": "0001",
        "bubun": "0002",
        "buildYear": "2010",
        "buyerGbn": "개인",
        "cdealDay": " ",
        "cdealType": " ",
        "dealAmount": "12,000",
        "dealDay": "15",
        "dealMonth": "7",
        "dealYear": "2024",
        "dealingGbn": "중개거래",
        "estateAgentSggNm": "서울 종로구",
        "excluUseAr": "59.99",
        "floor": "3",
        "jibun": "1-2",
        "landCd": "1",
        "landLeaseholdGbn": "N",
        "rgstDate": " ",
        "roadNm": "가상로1길",
        "roadNmBonbun": "00010",
        "roadNmBubun": "00000",
        "roadNmCd": "1234567",
        "roadNmSeq": "01",
        "roadNmSggCd": "11110",
        "roadNmbCd": "0",
        "sggCd": "11110",
        "slerGbn": "개인",
        "umdCd": "10100",
        "umdNm": "가상동",
    }
    item.update(overrides)
    return item


def make_page(
    items: list[dict[str, str | None]],
    *,
    total_count: int | None = None,
    page_no: int = 1,
    num_of_rows: int = 1000,
    result_code: str = "000",
    result_msg: str = "OK",
) -> bytes:
    """정상 응답 한 쪽. total_count를 주지 않으면 항목 수와 같게 둔다."""
    rows = []
    for item in items:
        fields = "".join(f"<{tag}>{escape(value)}</{tag}>" for tag, value in item.items() if value is not None)
        rows.append(f"<item>{fields}</item>")
    total = len(items) if total_count is None else total_count
    xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f"<response><header><resultCode>{result_code}</resultCode><resultMsg>{result_msg}</resultMsg></header>"
        f"<body><items>{''.join(rows)}</items><numOfRows>{num_of_rows}</numOfRows>"
        f"<pageNo>{page_no}</pageNo><totalCount>{total}</totalCount></body></response>"
    )
    return xml.encode("utf-8")


def gateway_error(code: str, err_msg: str, auth_msg: str = "가짜 오류 설명") -> bytes:
    """공공데이터포털 관문의 오류 응답.

    이 모양은 기술문서에 없다. 태그와 그 순서는 2026-12-21에 일부러 틀린 키로 받은 오류(30) 하나를
    따른다(docs/design_v0.1.md 변경 기록). 오류 이름은 errMsg에, 사람이 읽는 설명은 returnAuthMsg에 왔다.
    한도 오류(22)는 받아 본 적이 없고, 같은 모양으로 온다고 가정한다.
    """
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        "<OpenAPI_ServiceResponse>\n<cmmMsgHeader>\n"
        f"  <errMsg>{escape(err_msg)}</errMsg>\n"
        f"  <returnAuthMsg>{escape(auth_msg)}</returnAuthMsg>\n"
        f"  <returnReasonCode>{escape(code)}</returnReasonCode>\n"
        "</cmmMsgHeader>\n</OpenAPI_ServiceResponse>\n"
    ).encode()


FETCHED_AT = datetime(2026, 12, 19, 12, 0, tzinfo=UTC)


def items_for(key: UnitKey, n: int, **overrides: str | None) -> list[dict[str, str | None]]:
    """key 단위(지역코드, 계약월)에 맞는 가짜 거래 n개. 단지 일련번호만 서로 다르다."""
    year, month = key.deal_ym[:4], str(int(key.deal_ym[4:]))
    return [
        make_item(sggCd=key.lawd_cd, dealYear=year, dealMonth=month, aptSeq=f"{key.lawd_cd}-{i:04d}", **overrides)
        for i in range(n)
    ]


def unit_with(key: UnitKey, items: list[dict[str, str | None]]) -> tuple[CachedUnit, list[Trade]]:
    """가짜 원본 한 쪽으로 된 단위와, 그것을 읽은 거래들."""
    page = make_page(items)
    meta = UnitMeta(key.lawd_cd, key.deal_ym, FETCHED_AT, len(items), 1000, ("page_001.xml",))
    unit = CachedUnit(meta=meta, pages=(page,))
    trades = [item_to_trade(item, key, i) for i, item in enumerate(parse_envelope(page).items, start=1)]
    return unit, trades


class FakeTime:
    """sleep을 부르면 시계가 그만큼 간다. 요청 간격 시험에 쓴다."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.sleeps: list[float] = []

    def clock(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds
