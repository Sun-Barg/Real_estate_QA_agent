"""받을 지역 목록. v0.1은 서울 25개 구(결정 1).

지역코드는 법정동코드 10자리 중 앞 5자리(시군구)다. 2026-12-21에 행정표준코드관리시스템(code.go.kr)의
법정동코드 전체자료와 대조했고, 25개 모두 코드와 구 이름이 같았다(docs/design_v0.1.md 변경 기록).
넣기(load)는 항목마다 sggCd가 단위의 지역코드와 같은지 확인하고, 다르면 그 단위를 넣지 않는다.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Region:
    lawd_cd: str
    sido_nm: str
    sgg_nm: str


SEOUL = "서울특별시"

SEOUL_GU: tuple[Region, ...] = (
    Region("11110", SEOUL, "종로구"),
    Region("11140", SEOUL, "중구"),
    Region("11170", SEOUL, "용산구"),
    Region("11200", SEOUL, "성동구"),
    Region("11215", SEOUL, "광진구"),
    Region("11230", SEOUL, "동대문구"),
    Region("11260", SEOUL, "중랑구"),
    Region("11290", SEOUL, "성북구"),
    Region("11305", SEOUL, "강북구"),
    Region("11320", SEOUL, "도봉구"),
    Region("11350", SEOUL, "노원구"),
    Region("11380", SEOUL, "은평구"),
    Region("11410", SEOUL, "서대문구"),
    Region("11440", SEOUL, "마포구"),
    Region("11470", SEOUL, "양천구"),
    Region("11500", SEOUL, "강서구"),
    Region("11530", SEOUL, "구로구"),
    Region("11545", SEOUL, "금천구"),
    Region("11560", SEOUL, "영등포구"),
    Region("11590", SEOUL, "동작구"),
    Region("11620", SEOUL, "관악구"),
    Region("11650", SEOUL, "서초구"),
    Region("11680", SEOUL, "강남구"),
    Region("11710", SEOUL, "송파구"),
    Region("11740", SEOUL, "강동구"),
)
