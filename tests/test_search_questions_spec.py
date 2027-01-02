"""검색 시험의 질문 파일: 조문을 가리키는 글자, 받지 않는 값, 쓰고 다시 읽기. 질문과 법령ID는 모두 지어낸 것이다."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from real_estate_qa_agent import paths
from real_estate_qa_agent.errors import QuestionSetError
from real_estate_qa_agent.search_questions import SET_VERSION, questions_path
from real_estate_qa_agent.search_questions.spec import ArticleKey, SearchQuestion, dump_questions, load_questions

LINE = {
    "id": "easylaw-0001",
    "source": "easylaw",
    "source_id": "0001",
    "source_date": "2026-01-01",
    "question": "가상의 질문입니까?",
    "answers": [{"law_id": "000001", "jo": "000302"}],
}


def line(**changes: object) -> str:
    return json.dumps({**LINE, **changes}, ensure_ascii=False)


def test_article_is_named_by_six_digits() -> None:
    assert ArticleKey.of("000001", 3, 2) == ArticleKey("000001", "000302")
    assert ArticleKey.of("000001", 16).jo == "001600"
    assert ArticleKey.of("000001", 1118).jo == "111800"  # 민법처럼 조문이 네 자리인 법
    assert [ArticleKey("000001", jo).label for jo in ("000302", "001600", "111800")] == [
        "제3조의2",
        "제16조",
        "제1118조",
    ]


def test_articles_are_sorted_in_the_order_of_the_law() -> None:
    keys = [ArticleKey.of("000002", 1), ArticleKey.of("000001", 10), ArticleKey.of("000001", 3, 2)]
    keys += [ArticleKey.of("000001", 3), ArticleKey.of("000001", 4)]
    assert [(key.law_id, key.label) for key in sorted(keys)] == [
        ("000001", "제3조"),
        ("000001", "제3조의2"),
        ("000001", "제4조"),
        ("000001", "제10조"),
        ("000002", "제1조"),
    ]


@pytest.mark.parametrize("jo", ["3", "0003", "000000", "000002", "00030", "0003020", "제3조", "0003 2", "００0300"])
def test_wrong_article_number_is_refused(jo: str) -> None:
    with pytest.raises(ValueError, match="여섯 글자"):
        ArticleKey("000001", jo)


@pytest.mark.parametrize("law_id", ["", "주택임대차보호법", "12a", " 1"])
def test_wrong_law_id_is_refused(law_id: str) -> None:
    with pytest.raises(ValueError, match="법령ID"):
        ArticleKey(law_id, "000100")


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"source": "blog", "id": "blog-0001"}, "모르는 출처"),
        ({"id": "easylaw-0002"}, "출처의 번호와 다릅니다"),
        ({"id": "molit-0001"}, "출처의 번호와 다릅니다"),
        ({"source_date": "2026.01.01"}, "isoformat"),
        ({"source_date": "20260101"}, "YYYY-MM-DD"),
        ({"source_date": "2026-W01-4"}, "YYYY-MM-DD"),
        ({"question": " \n"}, "비었습니다"),
        ({"answers": []}, "정답 조문이 없습니다"),
        ({"answers": LINE["answers"] * 2}, "겹칩니다"),
    ],
)
def test_question_that_cannot_be_graded_is_refused(changes: dict[str, object], message: str) -> None:
    SearchQuestion.from_json(line())  # 고치지 않은 줄은 받는다
    with pytest.raises(ValueError, match=message):
        SearchQuestion.from_json(line(**changes))


def test_date_may_be_missing() -> None:
    assert SearchQuestion.from_json(line(source_date=None)).source_date is None


def test_file_is_written_and_read_back_unchanged(tmp_path: Path) -> None:
    """줄을 나누는 글자(U+2028)가 질문에 있어도 한 줄로 읽는다. 한글은 그대로, 줄바꿈은 어느 OS에서나 \\n이다."""
    first = SearchQuestion.from_json(line())
    second = SearchQuestion(
        id="molit-77",
        source="molit",
        source_id="77",
        source_date=None,
        question="두 줄로 적은\n가상의 질문\u2028입니다",
        answers=(ArticleKey.of("000002", 4), ArticleKey.of("000001", 3, 2)),
    )
    path = tmp_path / "dev.jsonl"
    dump_questions(path, [first, second])
    written = path.read_bytes()
    assert b"\r" not in written
    assert written.count(b"\n") == 2
    assert written.decode().split("\n")[0] == line()
    assert load_questions(path) == [first, second]
    dump_questions(path, load_questions(path))
    assert path.read_bytes() == written


def test_problem_in_the_file_is_told_by_line_without_the_question(tmp_path: Path) -> None:
    """읽지 못한 줄을 알리는 글에 시험 질문의 글이 섞이지 않는다. 검색 방법을 고치는 쪽의 화면에도 나올 수 있다."""
    path = tmp_path / "test.jsonl"
    for broken in (
        line(id="가상의 질문입니까?"),
        line(question=None),
        line(source_id=1, id="easylaw-1"),
        "[]",
        "{",
        "",
    ):
        path.write_text(line() + "\n" + broken + "\n", encoding="utf-8")
        with pytest.raises(QuestionSetError, match="2번째 줄을 읽지 못했습니다") as caught:
            load_questions(path)
        assert "가상의" not in str(caught.value)
    path.write_text(line() + "\n" + line() + "\n", encoding="utf-8")
    with pytest.raises(QuestionSetError, match="2번째 줄: 문항 번호가 겹칩니다: easylaw-0001"):
        load_questions(path)
    with pytest.raises(QuestionSetError, match="질문 파일이 없습니다"):
        load_questions(tmp_path / "none.jsonl")


def test_files_are_kept_under_the_repository() -> None:
    assert SET_VERSION == "v0.4"
    assert questions_path("dev") == paths.repo_root() / "questions" / "v0.4" / "dev.jsonl"
    assert questions_path("test").name == "test.jsonl"
    with pytest.raises(ValueError, match="dev, test"):
        questions_path("시험")
