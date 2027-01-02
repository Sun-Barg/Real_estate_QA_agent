"""테스트용 가짜 법령 응답과 가짜 법제처.

법령의 이름, 번호, 글은 모두 지어낸 것이다. 태그와 그 차례만 2026-12-23과 2027-01-02에 받은 목록과 본문을 따른다.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from xml.sax.saxutils import escape

import httpx
from fakes import FAKE_LAW_KEY, FakeTime


def article(
    number: int,
    branch: int | None = None,
    *,
    title: str = "목적",
    text: str = "",
    content: str | None = None,
    inside: str = "",
    note: str = "",
    key: str | None = None,
    kind: str = "조문",
    effective: str = "20250901",
) -> str:
    """조 하나. 글(조문내용)은 '제1조(제목)'과 text를 이은 것이고, content를 적으면 그것이다. inside에는 항을 적는다."""
    name = f"제{number}조" + (f"의{branch}" if branch else "")
    return (
        f'<조문단위 조문키="{key or f"{number:04}{branch or 0:02}1"}">\n<조문번호>{number}</조문번호>\n'
        + (f"<조문가지번호>{branch}</조문가지번호>\n" if branch else "")
        + f"<조문여부>{kind}</조문여부>\n<조문제목><![CDATA[{title}]]></조문제목>\n"
        f"<조문시행일자>{effective}</조문시행일자>\n<조문제개정유형>제정</조문제개정유형>\n<조문이동이전></조문이동이전>\n"
        "<조문이동이후></조문이동이후>\n<조문변경여부>N</조문변경여부>\n"
        f"<조문내용><![CDATA[{f'{name}({title}){text}' if content is None else content}]]></조문내용>\n{inside}"
        + (f"<조문참고자료><![CDATA[{note}]]></조문참고자료>\n" if note else "")
        + "</조문단위>\n"
    )


def heading(text: str, number: int = 1) -> str:
    """편, 장, 절, 관, 항의 제목. 조와 같은 태그로 오고 조문여부가 '전문'이다. 번호는 바로 뒤에 오는 조의 것이다."""
    return article(number, title="", content=f"      {text}", key=f"{number:04}000", kind="전문")


def piece(tag: str, number: str, text: str, inside: str = "", *, more: Sequence[str] = ()) -> str:
    """항, 호, 목 하나. 번호는 따로도 오고 글 앞에도 있다. 목 아래의 1), 2)는 태그 없이 줄마다 CDATA로 이어진다(more)."""
    lines = "\n".join(f"<![CDATA[{line}]]>" for line in [text, *more])
    return f"<{tag}>\n<{tag}번호><![CDATA[{number}]]></{tag}번호>\n<{tag}내용>{lines}\n</{tag}내용>{inside}</{tag}>\n"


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
    short_name: str = ""
    later: str = ""  # 조문시행일자문자열. 시행일이 따로인 조, 항, 호가 있는 법령에만 온다
    articles: str = article(1, text=" 이 법은 가짜 법령이다.")


def list_page(laws: Sequence[FakeLaw], *, total: int | None = None, code: str = "00", key: str = FAKE_LAW_KEY) -> bytes:
    """목록 조회의 응답. 실제 응답처럼 줄마다 요청한 키가 든 주소(법령상세링크)가 있다."""
    rows = "".join(
        f'<law id="{number}"><법령일련번호>{law.mst}</법령일련번호><현행연혁코드>{law.status}</현행연혁코드>'
        f"<법령명한글><![CDATA[{law.name}]]></법령명한글><법령약칭명><![CDATA[{law.short_name}]]></법령약칭명><법령ID>{law.law_id}</법령ID>"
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
        f"<법령명_한글><![CDATA[{law.name}]]></법령명_한글>\n<법령명약칭><![CDATA[{law.short_name}]]></법령명약칭>\n"
        f"<시행일자>{law.effective}</시행일자>\n"
        + (f"<조문시행일자문자열><![CDATA[{law.later}]]></조문시행일자문자열>\n" if law.later else "")
        + f"</기본정보>\n<조문>\n{law.articles}\n</조문>\n<부칙></부칙>\n</법령>"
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
