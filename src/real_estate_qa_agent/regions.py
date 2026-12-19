"""받을 지역 목록. v0.1은 서울 25개 구(결정 1).

지역코드는 법정동코드 10자리 중 앞 5자리(시군구)다. 아래 값은 2026-12-19에 기억으로 적었고
아직 행정표준코드관리시스템과 대조하지 않았다. 받기(fetch)는 응답의 sggCd가 요청한 코드와
같은지 확인하므로, 틀린 코드가 있으면 첫 적재에서 오류나 0건으로 드러난다.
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
