"""v0.2가 답하는 데이터의 범위.

시스템 프롬프트(prompts/의 가장 새 판)와 답 끝에 코드가 붙이는 안내(answer.py)가 같은 범위를 말해야 한다.
값은 여기 한 곳에 두고, 프롬프트 글에 같은 값이 적혀 있는지는 테스트가 확인한다.

DB에 실제로 든 것이 이 범위와 다를 수 있다(한 구, 한 달만 넣어 본 DB 등). 그러면 답 끝의 안내가 틀린 말이
되므로, ask는 시작할 때 scope_mismatches()로 DB를 한 번 세어 보고 다르면 경고한다.
"""

from __future__ import annotations

import psycopg

from .ingest import DEFAULT_FROM, DEFAULT_TO
from .regions import SEOUL_GU

DATA_SOURCE = "국토교통부 아파트 매매 실거래가 상세 자료(공공데이터포털 OpenAPI)"
REGION_LABEL = f"서울 {len(SEOUL_GU)}개 구"
FIRST_MONTH = DEFAULT_FROM  # 계약월 YYYY-MM
LAST_MONTH = DEFAULT_TO
# 원본을 API에서 받은 날. 이 날 뒤에 들어온 신고, 해제, 등기는 DB에 없다.
FETCHED_ON = "2026-12-19"


def scope_mismatches(conn: psycopg.Connection) -> list[str]:
    """DB의 거래가 위 범위와 다른 점. 같으면 빈 목록. 읽기 전용 계정으로도 돌 수 있게 apt_trade만 읽는다."""
    first, last, regions = conn.execute(
        "SELECT min(deal_ym), max(deal_ym), count(DISTINCT lawd_cd) FROM apt_trade"
    ).fetchone()
    if first is None:
        return ["DB에 거래가 한 건도 없습니다. 먼저 ingest load를 돌리세요."]
    found = []
    expected_first, expected_last = FIRST_MONTH.replace("-", ""), LAST_MONTH.replace("-", "")
    if (first, last) != (expected_first, expected_last):
        found.append(
            f"DB의 계약월은 {first[:4]}-{first[4:]} ~ {last[:4]}-{last[4:]}인데 "
            f"안내 문구는 {FIRST_MONTH} ~ {LAST_MONTH}라고 적습니다."
        )
    if regions != len(SEOUL_GU):
        found.append(f"DB에 거래가 있는 구는 {regions}개인데 안내 문구는 {REGION_LABEL}라고 적습니다.")
    return found
