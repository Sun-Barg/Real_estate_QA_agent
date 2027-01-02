"""테스트용 가짜 법령 응답과 가짜 법제처.

법령의 이름, 번호, 글은 모두 지어낸 것이다. 태그와 그 차례만 2026-12-23에 받은 목록과 본문을 따른다.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from xml.sax.saxutils import escape

import httpx
from fakes import FAKE_LAW_KEY, FakeTime

ARTICLE = (
    '<조문단위 조문키="0001001"><조문번호>1</조문번호><조문여부>조문</조문여부><조문제목><![CDATA[목적]]></조문제목>'
    "<조문시행일자>20250901</조문시행일자><조문제개정유형>제정</조문제개정유형><조문이동이전></조문이동이전>"
    "<조문이동이후></조문이동이후><조문변경여부>N</조문변경여부>"
    "<조문내용><![CDATA[제1조(목적) 이 법은 가짜 법령이다.]]></조문내용></조문단위>"
)


@dataclass(frozen=True)
class FakeLaw:
    name: str
    law_id: str
    mst: str
    kind: str = "법률"
    promulgated: str = "20250301"
    number: str = "12345"
    effective: str = "20250901"
    status: str = "현행"
    articles: str = ARTICLE


def list_page(laws: Sequence[FakeLaw], *, total: int | None = None, code: str = "00", key: str = FAKE_LAW_KEY) -> bytes:
    """목록 조회의 응답. 실제 응답처럼 줄마다 요청한 키가 든 주소(법령상세링크)가 있다."""
    rows = "".join(
        f'<law id="{number}"><법령일련번호>{law.mst}</법령일련번호><현행연혁코드>{law.status}</현행연혁코드>'
        f"<법령명한글><![CDATA[{law.name}]]></법령명한글><법령약칭명><![CDATA[]]></법령약칭명><법령ID>{law.law_id}</법령ID>"
        f"<공포일자>{law.promulgated}</공포일자><공포번호>{law.number}</공포번호><법령구분명>{law.kind}</법령구분명>"
        f"<시행일자>{law.effective}</시행일자><자법타법여부></자법타법여부>"
        f"<법령상세링크>/DRF/lawService.do?OC={escape(key)}&amp;target=eflaw&amp;MST={law.mst}</법령상세링크></law>"
        for number, law in enumerate(laws, start=1)
    )
    found = len(laws) if total is None else total
    return (
        '<?xml version="1.0" encoding="UTF-8"?><LawSearch><target>eflaw</target><키워드>가짜</키워드>'
        f"<section>lawNm</section><totalCnt>{found}</totalCnt><page>1</page><numOfRows>{len(laws)}</numOfRows>"
        f"<resultCode>{code}</resultCode><resultMsg>{'success' if code == '00' else 'fail'}</resultMsg>{rows}</LawSearch>"
    ).encode()


def body_page(law: FakeLaw) -> bytes:
    """본문 조회의 응답."""
    return (
        f'<?xml version="1.0" encoding="utf-8"?>\n<법령 법령키="{law.law_id}{law.promulgated}{law.number}">\n'
        f"<기본정보>\n<법령ID>{law.law_id}</법령ID>\n<공포일자>{law.promulgated}</공포일자>\n<공포번호>{law.number}</공포번호>\n"
        f'<언어>한글</언어>\n<법종구분 법종구분코드="A0002">{law.kind}</법종구분>\n'
        f"<법령명_한글><![CDATA[{law.name}]]></법령명_한글>\n<법령명약칭><![CDATA[]]></법령명약칭>\n"
        f"<시행일자>{law.effective}</시행일자>\n</기본정보>\n<조문>\n{law.articles}\n</조문>\n<부칙></부칙>\n</법령>"
    ).encode()


# 인증키나 IP가 등록한 것과 다를 때의 응답. 문장은 2027-01-02에 가이드의 견본 주소에서 읽은 것이고, 뿌리 태그는 모른다.
REFUSED = ("<Response><result>사용자 정보 검증에 실패하였습니다.</result><msg>가짜 안내</msg></Response>").encode()


class FakeLawApi:
    """가진 법령을 이름과 번호로 찾아 주는 가짜 법제처. 받은 요청을 적어 둔다.

    answers에 (주소의 끝 이름, 질의나 법령일련번호)를 적으면 그 요청에는 그 응답을 그대로 준다.
    """

    def __init__(
        self, laws: Sequence[FakeLaw], time: FakeTime, answers: dict[str, httpx.Response] | None = None
    ) -> None:
        self.laws = list(laws)
        self.time = time
        self.answers = answers or {}
        self.asked: list[str] = []
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        params = request.url.params
        asked = params["query"] if request.url.path.endswith("/lawSearch.do") else params["MST"]
        self.requests.append(request)
        self.asked.append(asked)
        self.time.now += 0.2
        if asked in self.answers:
            return self.answers[asked]
        if "query" in params:
            return httpx.Response(200, content=list_page([law for law in self.laws if asked in law.name]))
        (law,) = [law for law in self.laws if (law.mst, law.effective) == (asked, params["efYd"])]
        return httpx.Response(200, content=body_page(law))
