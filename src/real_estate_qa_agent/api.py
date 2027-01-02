"""공공데이터포털 '국토교통부_아파트 매매 실거래가 상세 자료' API 받기.

지키는 것(데이터와 인증키 규칙, 결정 5):
- 받은 단위는 저장소(data/raw/)에서 읽고 다시 요청하지 않는다.
- 요청 간격(1초. 기술문서의 초당 최대 30 tps보다 훨씬 느리다), 재시도하지 않기, 요청 수 상한(하루 한도 10,000보다
  아래), 인증키 가리기, 오류로 끝난 응답을 data/raw/_errors/에 남기기는 requester.py가 한다.
- 한도 오류(22, 23)는 ApiLimitError로 알린다(parse.parse_envelope). 받아 본 적이 없어 실제 모양은 모른다.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Self
from urllib.parse import unquote

import httpx

from .cache import CachedUnit, RawCache, UnitKey
from .errors import DataFormatError
from .parse import Envelope, parse_envelope
from .requester import DEFAULT_INTERVAL_S, Requester

BASE_URL = "https://apis.data.go.kr/1613000/RTMSDataSvcAptTradeDev/getRTMSDataSvcAptTradeDev"
# 한 쪽에 받을 건수. 기술문서에 최댓값이 없어, 첫 적재에서 실제로 1,000건씩 오는지 확인한다.
# 덜 오면 단위 전체 건수 확인에서 걸려 저장하지 않는다.
DEFAULT_ROWS_PER_PAGE = 1000
DEFAULT_MAX_REQUESTS = 9000


def normalize_service_key(raw: str | None) -> str | None:
    """포털의 Encoding 키(%로 인코딩된 것)가 들어오면 한 번 풀어 Decoding 키로 맞춘다.

    httpx가 요청할 때 값을 다시 인코딩하므로, 인코딩된 키를 그대로 쓰면 두 번 인코딩되어
    '등록되지 않은 서비스키'(30) 오류가 난다.
    """
    if raw is None:
        return None
    key = raw.strip()
    if not key:
        return None
    if "%" in key:
        key = unquote(key)
    return key


class RtmsClient:
    def __init__(
        self,
        cache: RawCache,
        service_key: str | None,
        *,
        rows_per_page: int = DEFAULT_ROWS_PER_PAGE,
        interval_s: float = DEFAULT_INTERVAL_S,
        max_requests: int = DEFAULT_MAX_REQUESTS,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.cache = cache
        self._rows = rows_per_page
        self._requester = Requester(
            cache.root,
            key=normalize_service_key(service_key),
            key_param="serviceKey",
            key_env="DATA_GO_KR_SERVICE_KEY",
            max_requests=max_requests,
            interval_s=interval_s,
            transport=transport,
            sleep=sleep,
            clock=clock,
            now=now,
        )

    @property
    def requests_sent(self) -> int:
        return self._requester.requests_sent

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def close(self) -> None:
        self._requester.close()

    def fetch_unit(self, key: UnitKey) -> tuple[CachedUnit, bool]:
        """단위 하나를 받는다. 돌려주는 bool은 저장본에서 읽었는지 여부."""
        if self.cache.has(key):
            return self.cache.read(key), True

        first_body, first = self._get_page(key, 1)
        total = first.total_count
        page_count = max(1, math.ceil(total / self._rows))
        bodies = [first_body]
        item_count = len(first.items)
        for page_no in range(2, page_count + 1):
            body, envelope = self._get_page(key, page_no)
            if envelope.total_count != total:
                raise DataFormatError(
                    f"{key}: 받는 사이에 전체 건수가 바뀌었습니다({total} → {envelope.total_count}). 저장하지 않았습니다."
                )
            bodies.append(body)
            item_count += len(envelope.items)
        if item_count != total:
            raise DataFormatError(
                f"{key}: API가 알려 준 전체 건수 {total}와 받은 항목 수 {item_count}가 다릅니다. 저장하지 않았습니다."
            )
        unit = self.cache.write(
            key, bodies, total_count=total, rows_per_page=self._rows, fetched_at=self._requester.now()
        )
        return unit, False

    def _get_page(self, key: UnitKey, page_no: int) -> tuple[bytes, Envelope]:
        body, envelope = self._requester.ask(
            BASE_URL,
            {"LAWD_CD": key.lawd_cd, "DEAL_YMD": key.deal_ym, "pageNo": page_no, "numOfRows": self._rows},
            parse_envelope,
            what=f"{key} {page_no}쪽",
            error_name=f"{key.lawd_cd}_{key.deal_ym}_p{page_no:03d}",
        )
        if envelope.page_no is not None and envelope.page_no != page_no:
            raise DataFormatError(f"{key}: {page_no}쪽을 요청했는데 {envelope.page_no}쪽이 왔습니다")
        return body, envelope
