"""법제처 응답(XML)을 읽는다. 네트워크와 파일은 모른다.

- parse_list: 목록. 이름으로 찾은 법령의 번호와 시행일자
- check_body: 본문이 청한 법령의 그 판인지. 받을 때 본다
- read_law: 본문을 조문으로 나눈 것. 넣을 때 쓴다

사양은 법제처의 OPEN API 가이드(2027-01-02에 다시 확인)이고, 가이드에 없는 것은 2027-01-02에 받은 법령 67개의 응답에서 본 대로
따른다. 가정과 다른 응답은 넘겨짚지 않고 DataFormatError로 알린다.
"""

from __future__ import annotations

import hashlib
import re
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, datetime

from ..errors import ApiError, DataFormatError

# 인증키나 IP가 등록한 것과 다를 때 오는 글. 200으로 오고 뿌리 태그가 무엇인지는 모르므로 글에서 찾는다.
_REFUSED = "사용자 정보 검증에 실패"
_LAW_ID = re.compile(r"[0-9]{6}")
_DATE = re.compile(r"[0-9]{8}")
_JO = re.compile(r"제([0-9]+)조(?:의([0-9]+))?")
_DELETED = re.compile(_JO.pattern + r" 삭제(?: ?<[^>]*>)?")
_MOVED = re.compile(rf"\[{_JO.pattern}으?로 이동 *<[^>]*>\]")
_HEADING = re.compile(r"제[0-9]+(편|장|절|관|항)(?:의[0-9]+)? ")
_LEVELS = ("편", "장", "절", "관", "항")  # 넓은 것부터. 항은 민법의 '제3관 파양' 아래에만 있다
_DRAWING = re.compile(r"<img[^>]*>(.*?)</img>", re.DOTALL)  # 계산식과 표의 그림. 안에 글자로 그린 것이 있다
_LATER = re.compile(r"([0-9]{8}):(.+)")  # 조문시행일자문자열의 한 줄. 20270617:제23조의4,제28조제2항제6호

# 조문단위와 그 안의 항, 호, 목에 올 수 있는 태그. 여기 없는 것이 오면 글을 빠뜨리지 않게 멈춘다(_check_tags).
_TAGS = {
    "조문단위": {
        *("조문번호", "조문가지번호", "조문여부", "조문제목", "조문시행일자", "조문제개정유형", "조문이동이전"),
        *("조문이동이후", "조문변경여부", "조문내용", "항", "조문참고자료"),
    },
    "항": {"항번호", "항제개정유형", "항제개정일자문자열", "항내용", "호"},
    "호": {"호번호", "호내용", "목"},
    "목": {"목번호", "목내용"},
}


@dataclass(frozen=True)
class ListedLaw:
    """목록의 한 줄. 본문을 받을 때 mst와 effective_on을 쓰고, 나머지는 받은 본문이 이 법령이 맞는지 견줄 때 쓴다."""

    law_id: str  # 법령ID. 개정되어도 바뀌지 않는다
    mst: str  # 법령일련번호. 개정될 때마다 바뀐다
    name: str
    kind: str  # 법률, 대통령령, 국토교통부령, 대법원규칙 등
    promulgated_on: date
    promulgation_no: str  # 앞의 0은 뗀다
    effective_on: date
    in_force: bool  # 현행연혁코드가 '현행'인지. 나머지는 연혁과 시행예정이다


@dataclass(frozen=True)
class Article:
    """조 하나. 글이 없는 조도 하나다. 글에서 뺀 것은 줄 앞뒤의 공백, 빈 줄, 그림의 주소뿐이다."""

    jo: str  # 조문번호 네 자리와 가지번호 두 자리. 제3조의2는 000302
    headings: tuple[str, ...]  # 이 조가 든 편, 장, 절, 관, 항의 제목. 넓은 것부터
    title: str  # 글이 없는 조는 빈 글
    body: str  # 조문내용, 항, 호, 목을 원문의 차례대로 줄바꿈으로 이은 글
    paragraphs: tuple[str, ...]  # 항마다의 글(그 항의 호와 목까지). 항으로 나뉘지 않은 조는 비어 있다
    note: str  # 조 끝의 표시. [전문개정 …], [본조신설 …], 헌법재판소의 결정, 유효기간. 없으면 빈 글
    effective_on: date
    deleted: bool  # 글이 없는 조. 삭제되었거나('제5조 삭제 <1989.12.30>') 다른 번호로 옮겨 가 번호만 남았다('제4조')


@dataclass(frozen=True)
class Law:
    """법령 하나의 판 하나. articles 앞의 이름과 차례는 law 표의 열과 같다(schema.sql)."""

    law_id: str
    mst: str
    name: str
    short_name: str  # 법령약칭. 없으면 빈 글
    kind: str
    promulgated_on: date
    promulgation_no: str
    effective_on: date
    fetched_at: datetime
    source_sha256: str  # 받은 본문의 해시
    articles: tuple[Article, ...]  # 번호 차례


def parse_list(body: bytes) -> tuple[ListedLaw, ...]:
    """목록 조회(lawSearch.do)의 응답. 찾은 줄이 한 쪽에 다 들어 있지 않으면 DataFormatError를 낸다."""
    root = _root(body, "LawSearch")
    code = _required(root, "resultCode")
    if code != "00":
        raise ApiError(code, root.findtext("resultMsg") or "")
    rows = tuple(_listed(item) for item in root.findall("law"))
    total = _required(root, "totalCnt")
    if total != str(len(rows)):
        raise DataFormatError(f"찾은 법령은 {total}건이라는데 응답에는 {len(rows)}건이 들어 있습니다")
    return rows


def _listed(item: ET.Element) -> ListedLaw:
    law_id = _required(item, "법령ID")
    if not _LAW_ID.fullmatch(law_id):
        raise DataFormatError(f"법령ID가 숫자 6자리가 아닙니다: {law_id!r}")
    return ListedLaw(
        law_id=law_id,
        mst=_required(item, "법령일련번호"),
        name=_required(item, "법령명한글"),
        kind=_required(item, "법령구분명"),
        promulgated_on=_date(item, "공포일자"),
        promulgation_no=_required(item, "공포번호").lstrip("0"),
        effective_on=_date(item, "시행일자"),
        in_force=_required(item, "현행연혁코드") == "현행",
    )


def check_body(body: bytes, law: ListedLaw) -> ET.Element:
    """본문 조회(lawService.do)의 응답이 목록에서 고른 그 법령의 그 판인지 보고, 맞으면 뿌리를 돌려준다."""
    root = _root(body, "법령")
    info = root.find("기본정보")
    if info is None:
        raise DataFormatError("응답에 <기본정보>가 없습니다")
    found = (
        _required(info, "법령ID"),
        _required(info, "법령명_한글"),
        _date(info, "공포일자"),
        _required(info, "공포번호").lstrip("0"),
        _date(info, "시행일자"),
    )
    asked = (law.law_id, law.name, law.promulgated_on, law.promulgation_no, law.effective_on)
    if found != asked:
        raise DataFormatError(f"다른 법령이나 다른 판의 본문이 왔습니다: {_shown(found)}. 청한 것: {_shown(asked)}")
    if root.find("조문/조문단위") is None:
        raise DataFormatError("응답에 조문이 하나도 없습니다")
    return root


def read_law(body: bytes, listed: ListedLaw, fetched_at: datetime) -> Law:
    """본문 조회의 응답을 조문으로 나눈다. 부칙, 별표, 서식은 읽지 않는다(v0.4 결정 2)."""
    root = check_body(body, listed)
    articles: list[Article] = []
    headings: dict[str, str] = {}
    later = _later(root, listed.effective_on)
    on = listed.promulgated_on
    amended = re.compile(rf"{on.year}\.{on.month}\.{on.day}(?![0-9])")  # 이 판에서 고친 글에 붙는 날
    for unit in root.iterfind("조문/조문단위"):
        try:
            _check_tags(unit)
            kind = _required(unit, "조문여부")
            if kind == "전문":  # 편, 장, 절, 관, 항의 제목. 그 아래의 첫 조 바로 앞에 온다
                for line in _lines(unit, "조문내용"):
                    headings = _enter(headings, line)
            elif kind == "조문":
                article = _article(unit, tuple(headings.values()))
                waiting = _JO.match(article.body)[0] in later and amended.search(f"{article.body}\n{article.note}")
                if waiting or article.effective_on > listed.effective_on:
                    raise DataFormatError("이 판의 시행일에는 아직 시행되지 않은 글이 들어 있습니다")
                if articles and article.jo <= articles[-1].jo:
                    raise DataFormatError("같은 조가 둘이거나 조의 차례가 번호의 차례와 다릅니다")
                articles.append(article)
            else:
                raise DataFormatError(f"처음 보는 조문여부입니다: {kind}")
        except DataFormatError as exc:
            raise DataFormatError(f"조문키 {unit.get('조문키')}: {exc}") from None
    return Law(
        law_id=listed.law_id,
        mst=listed.mst,
        name=listed.name,
        short_name=_text(root, "기본정보/법령명약칭"),
        kind=listed.kind,
        promulgated_on=listed.promulgated_on,
        promulgation_no=listed.promulgation_no,
        effective_on=listed.effective_on,
        fetched_at=fetched_at,
        source_sha256=hashlib.sha256(body).hexdigest(),
        articles=tuple(articles),
    )


def _later(root: ET.Element, effective_on: date) -> set[str]:
    """법령의 시행일보다 늦게 시행된다고 기본정보에 적힌 조, 항, 호의 이름.

    2027-01-02에 받은 법령의 본문은 모두 시행 중인 글이었다. 새로 생길 조, 항, 호는 없었고, 고칠 조에는 고치기 전의 글이 있었다.
    그렇지 않은 본문이 오면 알린다. 글이 바뀐 조에는 바꾼 판의 공포일이 적힌 표시(<개정 2026.9.8>, [본조신설 2026.9.8])가 붙으므로,
    늦게 시행되는 조에 이 판의 공포일이 있으면 아직 시행되지 않은 글이 온 것이다. 기본정보에는 이 판의 부칙이 예외로 적은 것만 있어
    일부만 가린다.
    """
    names: set[str] = set()
    for line in _lines(root, "기본정보/조문시행일자문자열"):
        match = _LATER.fullmatch(line)
        if match is None:
            raise DataFormatError(f"조문시행일자문자열이 처음 보는 모양입니다: {line}")
        if match[1] > f"{effective_on:%Y%m%d}":
            names.update(name.strip() for name in match[2].split(","))
    return names


def _enter(headings: dict[str, str], line: str) -> dict[str, str]:
    """제목 한 줄을 지난 뒤에 열려 있는 편, 장, 절, 관, 항. 새 장이 시작하면 앞 장과 그 안의 절부터 항까지가 끝난다."""
    match = _HEADING.match(line)
    if match is None:
        raise DataFormatError(f"편, 장, 절, 관, 항의 제목이 아닙니다: {line}")
    level = _LEVELS.index(match[1])
    return {name: text for name, text in headings.items() if _LEVELS.index(name) < level} | {match[1]: line}


def _article(unit: ET.Element, headings: tuple[str, ...]) -> Article:
    jo = f"{_required(unit, '조문번호'):0>4}{_text(unit, '조문가지번호'):0>2}"
    content = _lines(unit, "조문내용")
    found = _JO.match(content[0]) if content else None
    if found is None or f"{found[1]:0>4}{found[2] or '':0>2}" != jo or unit.get("조문키") != jo + "1":
        raise DataFormatError(f"조문번호({jo})가 조문키나 글의 번호와 다릅니다: {content[:1]}")
    pieces = unit.findall("항")
    title = _text(unit, "조문제목")
    text, note = " ".join(content), "\n".join(_lines(unit, "조문참고자료"))
    emptied = _DELETED.fullmatch(text) or (_JO.fullmatch(text) and _MOVED.fullmatch(note))
    deleted = emptied is not None and not pieces
    if not title and not deleted:
        raise DataFormatError(f"제목이 없는데 삭제되거나 옮겨 간 조의 모양이 아닙니다: {content[0]}")
    paragraphs = ["\n".join(_piece(piece)) for piece in pieces]
    # 항을 나누지 않고 호만 둔 조에서는 번호 없는 <항> 하나가 호를 감싸고 온다.
    numbered = [bool(_text(piece, "항번호")) for piece in pieces]
    if any(numbered) and not all(numbered):
        raise DataFormatError("번호가 있는 항과 없는 항이 섞여 있습니다")
    return Article(
        jo=jo,
        headings=headings,
        title=title,
        body="\n".join([*content, *paragraphs]),
        paragraphs=tuple(paragraphs) if all(numbered) else (),
        note=note,
        effective_on=_date(unit, "조문시행일자"),
        deleted=deleted,
    )


def _piece(piece: ET.Element) -> Iterator[str]:
    """항, 호, 목 하나의 줄들. 그 안의 호와 목까지 원문의 차례대로 낸다. 번호는 글 앞에도 적혀 있어 따로 붙이지 않는다."""
    _check_tags(piece)
    lines = _lines(piece, f"{piece.tag}내용")
    number = _text(piece, f"{piece.tag}번호")
    if number and not "".join(lines[:1]).startswith(number):
        raise DataFormatError(f"{piece.tag}번호({number})가 글의 앞에 없습니다: {lines[:1]}")
    yield from lines
    for inside in piece:
        if inside.tag in _TAGS:
            yield from _piece(inside)


def _check_tags(element: ET.Element) -> None:
    """모르는 태그, 두 번 나온 글, 글 안에 든 태그가 있으면 알린다. 그대로 읽으면 글의 일부가 말없이 빠진다."""
    tags = [child.tag for child in element]
    odd = [
        child.tag
        for child in element
        if child.tag not in _TAGS[element.tag] or (child.tag not in _TAGS and (len(child) or tags.count(child.tag) > 1))
    ]
    if odd:
        raise DataFormatError(f"<{element.tag}>에 처음 보는 모양의 태그가 있습니다: {', '.join(odd)}")


def _lines(parent: ET.Element, tag: str) -> list[str]:
    """태그 하나에 든 글의 줄들. 줄 앞뒤의 공백과 빈 줄을 뺀다. 태그가 없으면 빈 목록이다.

    계산식과 작은 표는 그림의 주소와, 같은 것을 글자로 그린 것이 함께 온다. 주소는 빼고, 그린 것은 줄 앞의 공백을 남긴다.
    공백까지 빼면 분수의 선이 다른 글 아래로 옮겨 가 다른 식으로 읽힌다.
    """
    lines: list[str] = []
    for number, part in enumerate(_DRAWING.split(parent.findtext(tag) or "")):
        drawn = number % 2 == 1  # 나눈 것의 홀수 번째가 그림 안의 글이다
        found = [line.rstrip() if drawn else line.strip() for line in part.splitlines() if line.strip()]
        if "<img" in part or (drawn and not found):
            raise DataFormatError(f"<{tag}>에 글자로 그린 것이 없거나 닫히지 않은 그림이 있습니다")
        lines += found
    return lines


def _text(parent: ET.Element, tag: str) -> str:
    return (parent.findtext(tag) or "").strip()


def _shown(values: tuple[object, ...]) -> str:
    return " ".join(map(str, values))


def _root(body: bytes, tag: str) -> ET.Element:
    if _REFUSED.encode() in body:
        raise ApiError(
            "인증 실패",
            "법제처가 인증키를 받아 주지 않았습니다. .env의 LAW_GO_KR_OC와, OPEN API 신청에 등록한 IP나 도메인이 "
            "지금 쓰는 PC의 것과 같은지 확인하세요",
        )
    try:
        root = ET.fromstring(body)
    except ET.ParseError as exc:
        raise DataFormatError(f"XML로 읽을 수 없는 응답입니다: {exc}") from None
    if root.tag != tag:
        raise DataFormatError(f"처음 보는 응답 모양입니다: <{root.tag}>")
    return root


def _required(parent: ET.Element, tag: str) -> str:
    value = _text(parent, tag)
    if not value:
        raise DataFormatError(f"<{parent.tag}>에 <{tag}>가 없거나 비어 있습니다")
    return value


def _date(parent: ET.Element, tag: str) -> date:
    value = _required(parent, tag)
    try:
        if not _DATE.fullmatch(value):
            raise ValueError
        return date(int(value[:4]), int(value[4:6]), int(value[6:]))
    except ValueError:
        raise DataFormatError(f"<{tag}>가 YYYYMMDD 모양의 날짜가 아닙니다: {value!r}") from None
