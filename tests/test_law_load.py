"""법령 넣기(law load)와 넣은 법령의 목록(law report) 시험: 조문으로 나누기, 표에 넣고 읽기, 명령.

가짜 법령은 fake_law.py에 있다. DB를 쓰는 시험은 임시 스키마에서 돈다(conftest.py의 db_conn).
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path

import psycopg
import pytest
from fake_law import FakeLaw, article, body_page, heading, list_page, piece

from real_estate_qa_agent import db
from real_estate_qa_agent.errors import DataFormatError
from real_estate_qa_agent.law import __main__ as law_cli
from real_estate_qa_agent.law.db import read_laws, replace_laws
from real_estate_qa_agent.law.parse import Article, Law, parse_list, read_law
from real_estate_qa_agent.law.store import LawStore, Saved

RECEIVED_AT = datetime(2026, 1, 1, 15, 30, tzinfo=UTC)
HOUSE = FakeLaw(
    "가짜주택법",
    "900001",
    "500001",
    short_name="가짜집법",
    articles=heading("제1편 총칙 <개정 2025.3.1>")
    + heading("제1장 통칙")
    + article(1, text=" 이 법은 가짜 법령이다.\n\n  두 번째 줄이다. ")
    + heading("제2장 집", 2)
    + heading("제1절 짓기", 2)
    + heading("제1관 재료", 2)
    + heading("제1항 나무", 2)
    + article(
        2,
        title="짓기",
        inside=piece(
            "항",
            "①",
            "① 집은 다음과 같이 짓는다.",
            piece(
                "호",
                "1.",
                "  1. 나무 집",
                piece("목", "가.", "    가. 큰 집", more=["      1) 방", "      2) 마당"])
                + piece("목", "나.", "    나. 작은 집"),
            )
            + piece("호", "2.", "  2. 돌 집"),
        )
        + piece("항", "②", "② 삭제 <2025.3.1>"),
        note="[전문개정 2025.3.1]",
    )
    + article(
        2, 2, title="꾸미기", text=" 집은 다음과 같이 꾸민다.", inside=piece("항", "", "", piece("호", "1.", "1. 벽"))
    )
    + heading("제2항 돌", 3)
    + article(3, title="", content="제3조 삭제 <2025.3.1>")
    + heading("제2절 고치기", 4)
    + article(4, title="고치기", text=" 고친다.", effective="20250801")
    + heading("제2편 보칙", 5)
    + article(5, title="그 밖의 것", text=" 없다."),
)
HOUSE_DECREE = FakeLaw("가짜주택법 시행령", "900002", "500002", kind="대통령령")
LEASE = FakeLaw("가짜 임대에 관한 법률", "900005", "500005", number="01234")
LAWS = [HOUSE, HOUSE_DECREE, LEASE]
NAMES = [HOUSE.name, LEASE.name]


def read(law: FakeLaw) -> Law:
    (listed,) = parse_list(list_page([law]))
    return read_law(body_page(law), listed, RECEIVED_AT)


def test_law_is_split_into_articles_with_the_headings_over_them() -> None:
    law = read(HOUSE)
    part, chapter = "제1편 총칙 <개정 2025.3.1>", "제2장 집"
    wood = (part, chapter, "제1절 짓기", "제1관 재료", "제1항 나무")
    on = date(2025, 9, 1)
    building = (
        "① 집은 다음과 같이 짓는다.\n1. 나무 집\n가. 큰 집\n1) 방\n2) 마당\n나. 작은 집\n2. 돌 집",
        "② 삭제 <2025.3.1>",
    )
    assert law.articles == (
        Article(
            "000100",
            (part, "제1장 통칙"),
            "목적",
            "제1조(목적) 이 법은 가짜 법령이다.\n두 번째 줄이다.",
            (),
            "",
            on,
            False,
        ),
        Article(
            "000200",
            wood,
            "짓기",
            "\n".join(["제2조(짓기)", *building]),
            building,
            "[전문개정 2025.3.1]",
            on,
            False,
        ),
        # 항을 나누지 않고 호만 둔 조는 항이 없는 것으로 본다.
        Article(
            "000202",
            wood,
            "꾸미기",
            "제2조의2(꾸미기) 집은 다음과 같이 꾸민다.\n1. 벽",
            (),
            "",
            on,
            False,
        ),
        Article("000300", (*wood[:-1], "제2항 돌"), "", "제3조 삭제 <2025.3.1>", (), "", on, True),
        Article(
            "000400",
            (part, chapter, "제2절 고치기"),
            "고치기",
            "제4조(고치기) 고친다.",
            (),
            "",
            date(2025, 8, 1),
            False,
        ),
        Article("000500", ("제2편 보칙",), "그 밖의 것", "제5조(그 밖의 것) 없다.", (), "", on, False),
    )
    assert replace(law, articles=()) == Law(
        law_id="900001",
        mst="500001",
        name="가짜주택법",
        short_name="가짜집법",
        kind="법률",
        promulgated_on=date(2025, 3, 1),
        promulgation_no="12345",
        effective_on=on,
        fetched_at=RECEIVED_AT,
        source_sha256=hashlib.sha256(body_page(HOUSE)).hexdigest(),
        articles=(),
    )


@pytest.mark.parametrize(
    ("title", "content", "note", "deleted"),
    [
        ("", "제3조 삭제", "", True),
        ("", "제3조 삭제<2025.3.1>", "", True),
        ("", "제3조\n삭제 <2025.3.1>", "", True),
        ("옛 제목", "제3조 삭제 <2025.3.1>", "", True),
        ("삭제", "제3조(삭제) 삭제한다.", "", False),
        ("", "제3조", "[제9조로 이동 <2025.3.1>]", True),
        ("", "제3조", "[제4조의10으로 이동  <2025.3.1>]", True),
        ("옮김", "제3조(옮김) 옮긴다.", "[제9조로 이동 <2025.3.1>]", False),
    ],
)
def test_article_is_deleted_only_when_nothing_else_is_left(title: str, content: str, note: str, deleted: bool) -> None:
    (found,) = read(replace(LEASE, articles=article(3, title=title, content=content, note=note))).articles
    assert (found.deleted, found.body, found.note) == (deleted, content, note)


def test_formula_keeps_its_drawing_and_loses_the_address_of_its_picture() -> None:
    drawn = (
        '① 다음 식으로 셈한다. \n<img src="http://가짜/1"  alt="img1" >\n'
        "              \n   값 =  가  +  나 \n             ──\n              다   \n\n</img>\n  ※ 가: 면적 "
        '\n<img src="http://가짜/2"  alt="img2" >\n │가 = 라│\n</img>'
    )
    (found,) = read(replace(LEASE, articles=article(1, inside=piece("항", "①", drawn)))).articles
    assert found.paragraphs == (
        "① 다음 식으로 셈한다.\n   값 =  가  +  나\n             ──\n              다\n※ 가: 면적\n │가 = 라│",
    )


@pytest.mark.parametrize(
    "later",
    [
        "20250901:제1조의2",  # 이 판의 시행일과 같은 날
        "20260301:제1조, 제2조",  # 늦게 고쳐질 조. 고치기 전의 글이라 이 판의 공포일이 붙은 표시가 없다
        "20260301:제1조의2제3항",  # 항만 늦게 고쳐진다. 표시는 지금 시행된 다른 항의 것일 수 있어 가리지 못한다
        "20260301:제1조의20,제3조",  # 본문에 없는 조
    ],
)
def test_law_with_parts_that_come_into_force_later_is_read(later: str) -> None:
    before = article(1, note="[전문개정 2024.3.1]") + article(1, 2, note="[본조신설 2025.3.1]")
    law = replace(LEASE, articles=before + article(2, text=" 옛 글이다. <개정 2012.5.3, 2025.3.10>"), later=later)
    assert [found.jo for found in read(law).articles] == ["000100", "000102", "000200"]


@pytest.mark.parametrize(
    ("later", "message"),
    [
        ("20260301:제3조, 제1조의2", "조문키 0001021: 이 판의 시행일에는 아직 시행되지 않은 글이 들어 있습니다"),
        ("20260301:제3조,제1조의2", "조문키 0001021: 이 판의 시행일에는 아직 시행되지 않은 글이 들어 있습니다"),
        ("20250801:제1조\n20260301:제2조", "조문키 0002001: 이 판의 시행일에는 아직 시행되지 않은 글이 들어 있습니다"),
        ("제1조의2", "조문시행일자문자열이 처음 보는 모양입니다: 제1조의2"),
    ],
)
def test_text_that_came_before_its_day_is_told(later: str, message: str) -> None:
    """공포일이 붙은 표시는 조 끝에도(본조신설) 글 안에도(개정) 온다."""
    changed = article(1, 2, note="[본조신설 2025.3.1]") + article(2, text=" 새 글이다. <개정 2024.3.1, 2025.3.1>")
    with pytest.raises(DataFormatError, match=message):
        read(replace(LEASE, articles=article(1) + changed, later=later))


@pytest.mark.parametrize(
    ("articles", "message"),
    [
        (article(1, kind="부칙"), "처음 보는 조문여부입니다: 부칙"),
        (heading("총칙") + article(1), "편, 장, 절, 관, 항의 제목이 아닙니다: 총칙"),
        (article(1, effective="20250902"), "아직 시행되지 않은 글이 들어 있습니다"),
        (article(1) + article(1), "같은 조가 둘이거나"),
        (article(2) + article(1, 2), "차례가 번호의 차례와 다릅니다"),
        (article(1, key="0002001"), r"조문번호\(000100\)가 조문키나 글의 번호와 다릅니다"),
        (article(1, content="제1조의2(목적)"), "글의 번호와 다릅니다"),
        (article(1, content="목적"), "글의 번호와 다릅니다"),
        (article(1, content=""), "글의 번호와 다릅니다"),
        (article(1, title="", text=" 제목이 없다."), "옮겨 간 조의 모양이 아닙니다"),
        (article(1, title="", content="제1조 삭제 <2025.3.1>\n남은 글"), "옮겨 간 조의 모양이 아닙니다"),
        (
            article(1, title="", content="제1조 삭제", inside=piece("항", "①", "① 남은 항")),
            "옮겨 간 조의 모양이 아닙니다",
        ),
        (article(1, title="", content="제1조"), "옮겨 간 조의 모양이 아닙니다"),
        (
            article(1, title="", content="제1조", note="[종전 제1조는 제9조로 이동 <2025.3.1>]"),
            "옮겨 간 조의 모양이 아닙니다",
        ),
        (
            article(1, title="", content="제1조", note="[제9조로 이동 <2025.3.1>]\n[본조신설 2025.3.1]"),
            "옮겨 간 조의 모양이 아닙니다",
        ),
        (article(1, text=' 식이다.<img src="가짜"> \n </img>'), "<조문내용>에 글자로 그린 것이 없거나"),
        (article(1, text=' 식이다.<img src="가짜"> 가 + 나'), "닫히지 않은 그림이 있습니다"),
        (article(1, inside=piece("항", "①", "① 항") + piece("항", "", "번호 없는 항")), "섞여 있습니다"),
        (article(1, inside=piece("항", "①", "번호가 빠진 글")), r"항번호\(①\)가 글의 앞에 없습니다"),
        (article(1, inside=piece("항", "①", "① 항", piece("호", "1.", ""))), r"호번호\(1\.\)가 글의 앞에 없습니다"),
        (article(1, inside="<표>빠뜨릴 글</표>"), "<조문단위>에 처음 보는 모양의 태그가 있습니다: 표"),
        (
            article(1, inside=piece("항", "①", "① 항", "<목>빠뜨릴 글</목>")),
            "<항>에 처음 보는 모양의 태그가 있습니다: 목",
        ),
        (article(1, inside="<조문참고자료>앞<b>뒤</b></조문참고자료>"), "태그가 있습니다: 조문참고자료"),
        (article(1, inside="<조문내용>둘째 글</조문내용>"), "태그가 있습니다: 조문내용, 조문내용"),
    ],
)
def test_shape_not_seen_before_is_told_instead_of_losing_text(articles: str, message: str) -> None:
    with pytest.raises(DataFormatError, match=rf"^조문키 \d{{7}}: .*{message}"):
        read(replace(LEASE, articles=articles))


def test_saved_body_must_be_the_law_on_the_list() -> None:
    (listed,) = parse_list(list_page([HOUSE]))
    with pytest.raises(DataFormatError, match="다른 법령이나 다른 판의 본문"):
        read_law(body_page(LEASE), listed, RECEIVED_AT)


# ---- 표


def test_laws_read_back_are_the_laws_put_in(db_conn: psycopg.Connection) -> None:
    house, decree, lease = map(read, LAWS)
    replace_laws(db_conn, [house, decree, lease])
    assert read_laws(db_conn) == [lease, house, decree]  # 이름 차례
    with pytest.raises(psycopg.errors.UniqueViolation):
        replace_laws(db_conn, [replace(decree, articles=decree.articles * 2)])
    assert read_laws(db_conn) == [lease, house, decree]
    replace_laws(db_conn, [decree])
    assert read_laws(db_conn) == [decree]


# ---- 명령


@pytest.fixture
def conn(db_conn: psycopg.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> psycopg.Connection:
    """명령이 여는 연결도 임시 스키마를 보고(PGOPTIONS는 libpq가 읽는 변수다), 저장본은 임시 폴더에서 읽게 한다."""
    schema = db_conn.execute("SELECT current_schema()").fetchone()[0]
    monkeypatch.setenv("PGOPTIONS", f"-c search_path={schema}")
    monkeypatch.setenv("RAW_DIR", str(tmp_path))
    monkeypatch.setattr(law_cli, "read_names", lambda: NAMES)
    return db_conn


def save(root: Path, laws: Sequence[FakeLaw] = LAWS, names: Sequence[str] = NAMES) -> None:
    """law fetch가 받아 둔 것처럼 저장한다."""
    store = LawStore(root / "law")
    for name in names:
        page = list_page([law for law in laws if name in law.name])
        store.write(store.list_dir(name), Saved(page, RECEIVED_AT), {})
    for law, listed in zip(laws, parse_list(list_page(laws)), strict=True):
        store.write(store.body_dir(listed), Saved(body_page(law), RECEIVED_AT), {})


def test_load_puts_every_saved_law_in_and_report_lists_them(conn: psycopg.Connection, tmp_path: Path, capsys) -> None:
    save(tmp_path)
    assert law_cli.main(["load"]) == 0
    assert "넣기 끝: 법령 3개, 조문 7개(글이 없는 조 1개는 따로 셌습니다)." in capsys.readouterr().err
    assert read_laws(conn) == [read(LEASE), read(HOUSE), read(HOUSE_DECREE)]

    out = tmp_path / "new" / "laws.md"
    assert law_cli.main(["report", "--out", str(out)]) == 0
    text = out.read_text(encoding="utf-8")
    assert "- 법령 3개, 조문 7개.\n- 삭제되었거나 다른 번호로 옮겨 가 글이 없는 조 1개는 따로 셌다.\n" in text
    assert "| 시행 | 조문 | 글이 없는 조 | 받은 때 | 해시 |\n" in text
    lines = [line for line in text.splitlines() if line.startswith("| 가짜")]
    rows = [[cell.strip() for cell in line.strip("|").split("|")] for line in lines]
    received = "2026-01-02 00:30:00+09:00"
    assert rows == [
        [*start, "2025-09-01", *counts, received, f"`{hashlib.sha256(body_page(law)).hexdigest()}`"]
        for law, start, counts in [
            (LEASE, [LEASE.name, "법률", "900005", "500005", "2025-03-01 제1234호"], ["1", "0"]),
            (HOUSE, [HOUSE.name, "법률", "900001", "500001", "2025-03-01 제12345호"], ["5", "1"]),
            (HOUSE_DECREE, [HOUSE_DECREE.name, "대통령령", "900002", "500002", "2025-03-01 제12345호"], ["1", "0"]),
        ]
    ]


def test_load_tells_every_law_it_cannot_read_and_keeps_the_table(
    conn: psycopg.Connection, tmp_path: Path, capsys
) -> None:
    save(tmp_path / "before", [HOUSE_DECREE], [])
    before = [read(HOUSE_DECREE)]
    replace_laws(conn, before)
    save(tmp_path, [replace(HOUSE, articles=article(1, kind="부칙")), HOUSE_DECREE, LEASE])
    (tmp_path / "law" / "body" / "900005_500005_20250901").rename(tmp_path / "gone")
    assert law_cli.main(["load"]) == 1
    told = capsys.readouterr().err
    assert "DB를 바꾸지 않았습니다.\n「가짜주택법」: 조문키 0001001: 처음 보는 조문여부입니다: 부칙\n" in told
    assert "「가짜 임대에 관한 법률」: 본문을 받지 않았습니다. 먼저 law fetch를 돌리세요\n" in told
    assert read_laws(conn) == before


def test_load_needs_the_list_of_every_name(conn: psycopg.Connection, tmp_path: Path, capsys) -> None:
    save(tmp_path, names=[HOUSE.name])
    assert law_cli.main(["load"]) == 1
    assert f"먼저 law fetch를 돌리세요: {LEASE.name}\n" in capsys.readouterr().err


def test_load_waits_for_no_other_load(conn: psycopg.Connection, tmp_path: Path, capsys) -> None:
    save(tmp_path)
    with db.loader_lock(conn):
        assert law_cli.main(["load"]) == 1
    assert "다른 적재가 이 DB에서 돌고 있습니다" in capsys.readouterr().err


def test_report_needs_the_table_and_a_new_file(conn: psycopg.Connection, tmp_path: Path, monkeypatch, capsys) -> None:
    out = tmp_path / "laws.md"
    assert law_cli.main(["report", "--out", str(out)]) == 1
    assert "먼저 law load를 돌리세요" in capsys.readouterr().err
    monkeypatch.setenv("POSTGRES_PORT", "1")
    assert law_cli.main(["report", "--out", str(out)]) == 1
    assert "DB에 연결하지 못했습니다" in capsys.readouterr().err
    out.write_text("앞서 쓴 결과", encoding="utf-8")
    assert law_cli.main(["report", "--out", str(out)]) == 1  # DB에 닿기 전에 멈춘다
    assert "이미 있는 파일입니다" in capsys.readouterr().err
    assert out.read_text(encoding="utf-8") == "앞서 쓴 결과"
