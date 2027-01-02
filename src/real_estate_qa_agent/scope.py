"""v0.2가 답하는 데이터의 범위.

시스템 프롬프트(prompts/의 가장 새 판)와 답 끝에 코드가 붙이는 안내(answer.py)가 같은 범위를 말해야 한다.
값은 여기 한 곳에 두고, 프롬프트 글에 같은 값이 적혀 있는지는 테스트가 확인한다.

DB에 실제로 든 것이 이 범위와 다를 수 있다(한 구, 한 달만 넣어 본 DB 등). 그러면 답 끝의 안내가 틀린 말이
되므로, ask는 시작할 때 scope_mismatches()로 DB를 한 번 세어 보고 다르면 경고한다. 받은 날은 적재 기록(load_log)에만
있고 ask의 읽기 전용 계정은 그 표를 읽지 못한다. 그래서 DB를 바꾸는 명령인 ingest load가 끝날 때
fetched_on_mismatch()로 견준다.
"""

from __future__ import annotations

import psycopg

from .regions import SEOUL_GU

DATA_SOURCE = "국토교통부 아파트 매매 실거래가 상세 자료(공공데이터포털 OpenAPI)"
REGION_LABEL = f"서울 {len(SEOUL_GU)}개 구"
# 계약월 YYYY-MM. 기간을 적지 않은 fetch와 load도 이 기간을 쓴다(ingest.py).
FIRST_MONTH = "2020-01"
LAST_MONTH = "2026-10"
# 원본을 API에서 받은 날(한국 시간). 이 날 뒤에 들어온 신고, 해제, 등기는 DB에 없다. 단위마다 받은 때는 저장본의
# meta.json과 load_log에 있다. 시스템 프롬프트의 글에도 이 날짜가 적혀 있고 그 글은 판마다 굳혀 두므로, 새로 받은
# 자료로 답하게 하려면 이 값과 프롬프트의 새 판을 함께 고친다.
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


def fetched_on_mismatch(conn: psycopg.Connection) -> str | None:
    """DB에 든 자료를 API에서 받은 날이 FETCHED_ON과 다르면 그 사정을 적은 글. 같거나 넣은 것이 없으면 None.

    단위마다 마지막 적재 기록의 받은 때를 한국 날짜로 본다. load_log를 읽으므로 적재 계정의 연결로만 돈다.
    """
    first, last = conn.execute(
        "SELECT min(day), max(day) FROM ("
        "SELECT DISTINCT ON (lawd_cd, deal_ym) (fetched_at AT TIME ZONE 'Asia/Seoul')::date::text AS day "
        "FROM load_log ORDER BY lawd_cd, deal_ym, load_id DESC) AS latest"
    ).fetchone()
    if first is None or first == last == FETCHED_ON:
        return None
    days = first if first == last else f"{first} ~ {last}"
    return (
        f"DB의 자료를 API에서 받은 날은 {days}인데 답 끝의 안내와 시스템 프롬프트는 {FETCHED_ON}라고 적습니다. "
        "이 자료로 답하게 하려면 scope.py의 FETCHED_ON을 고치고 시스템 프롬프트의 새 판을 만드세요."
    )
