"""법제처 국가법령정보 공동활용 OPEN API에서 법령을 받는다.

법령 하나에 요청을 둘 쓴다.
- 목록(lawSearch.do): 이름으로 찾아 법령ID, 법령일련번호, 시행일자를 얻는다. 법률 하나를 찾으면 그 시행령과 시행규칙도 같은
  응답에 들어 있다.
- 본문(lawService.do): 그 법령일련번호와 시행일자로 조문 전체를 받는다.

가이드에는 공포일을 기준으로 하는 쪽(target=law)과 시행일을 기준으로 하는 쪽(target=eflaw)이 따로 있다. 받은 날 시행 중인 판을
넣기로 했으므로(v0.4 결정 2) 둘 다 시행일 쪽을 쓴다.

- 저장본이 있으면 요청하지 않는다. 요청 간격, 재시도하지 않기, 요청 수 상한, 인증키 가리기, 오류로 끝난 응답을 남기기는
  requester.py가 한다.
- 응답이 청한 것이 맞는지 확인한 뒤에만 저장한다(parse.parse_list, parse.check_body).
- 하루 한도는 공개된 곳을 찾지 못했다(2026-12-23). HTTP 429가 아닌 한도 오류는 받아 본 적이 없어 모양을 모르고, 모르는
  응답이 오면 거기서 멈춘다.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any, Self

from ..requester import Requester
from .parse import ListedLaw, check_body, parse_list
from .store import LawStore, Saved

LIST_URL = "https://www.law.go.kr/DRF/lawSearch.do"
BODY_URL = "https://www.law.go.kr/DRF/lawService.do"
DEFAULT_MAX_REQUESTS = 200
# 본문은 별표까지 한 번에 오므로 거래 한 쪽보다 오래 기다린다.
TIMEOUT_S = 120.0


class LawClient:
    def __init__(
        self, root: Path, key: str | None, *, max_requests: int = DEFAULT_MAX_REQUESTS, **requester_options: Any
    ) -> None:
        """requester_options는 Requester에 그대로 넘긴다. 테스트가 가짜 통신과 가짜 시계를 넣는 자리다."""
        self.store = LawStore(root)
        self._requester = Requester(
            self.store.root,
            key=key,
            key_param="OC",
            key_env="LAW_GO_KR_OC",
            max_requests=max_requests,
            timeout_s=TIMEOUT_S,
            **requester_options,
        )

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def close(self) -> None:
        self._requester.close()

    @property
    def requests_sent(self) -> int:
        return self._requester.requests_sent

    def fetch_list(self, name: str) -> Saved:
        """이름으로 찾은 현행 법령의 목록."""
        params = {"target": "eflaw", "type": "XML", "nw": 3, "display": 100, "query": name}
        return self._fetch(self.store.list_dir(name), LIST_URL, params, parse_list, f"「{name}」의 목록")

    def fetch_body(self, law: ListedLaw) -> Saved:
        """목록에서 고른 법령의 본문."""
        params = {"target": "eflaw", "type": "XML", "MST": law.mst, "efYd": f"{law.effective_on:%Y%m%d}"}
        folder = self.store.body_dir(law)
        return self._fetch(folder, BODY_URL, params, lambda body: check_body(body, law), f"「{law.name}」의 본문")

    def _fetch(
        self,
        folder: Path,
        url: str,
        params: dict[str, str | int],
        check: Callable[[bytes], object],
        what: str,
    ) -> Saved:
        saved = self.store.read(folder)
        if saved is None:
            body, _ = self._requester.ask(url, params, check, what=what, error_name=f"law_{folder.parent.name}")
            saved = Saved(body, self._requester.now())
            self.store.write(folder, saved, {"url": url, **params})
        return saved
