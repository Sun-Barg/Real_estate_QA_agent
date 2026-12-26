"""손으로 붙인 세부 원인 파일을 읽는 시험. DB와 모델을 쓰지 않는다."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from real_estate_qa_agent.errors import EvaluateError
from real_estate_qa_agent.evaluate.causes import CAUSES, causes_path, read_causes

WRONG = {("A01", 1), ("A01", 2), ("B01", 3)}


def line(question_id: Any = "A01", repeat: Any = 1, cause: Any = "해제 건 처리", why: Any = "까닭") -> str:
    entry = {"question_id": question_id, "repeat": repeat, "cause": cause, "why": why}
    return json.dumps(entry, ensure_ascii=False)


def read(tmp_path: Path, *lines: str, end: str = "\n", encoding: str = "utf-8") -> dict[tuple[str, int], str]:
    path = tmp_path / "run_causes.jsonl"
    path.write_bytes("".join(text + end for text in lines).encode(encoding))
    return read_causes(path, WRONG)


def test_decided_causes_and_their_order() -> None:
    """2026-12-24에 정한 것 5. 시험 세트를 돌린 뒤에는 고치지 않는다. 새로 보인 원인은 '기타'로 센다."""
    assert CAUSES == (
        "지역·기간·면적 조건",
        "해제 건 처리",
        "집계와 단위",
        "정렬과 상위 N",
        "날짜 기준",
        "묻지 않은 행을 함께 적음",
        "질문 해석",
        "기타",
    )


def test_causes_are_read_from_the_results_folder_of_this_version(causes_dir: Path) -> None:
    """이 판의 결과 폴더(paths.results_dir)에서 실행 이름으로 찾는다. 그 폴더가 저장소의 어디인지는 tests/test_paths.py가 본다."""
    assert causes_path("dev-1") == causes_dir / "dev-1_causes.jsonl"


def test_run_without_a_file_has_no_causes(tmp_path: Path) -> None:
    assert read_causes(tmp_path / "never_causes.jsonl", WRONG) == {}


@pytest.mark.parametrize(("end", "encoding"), [("\n", "utf-8"), ("\r\n", "utf-8-sig"), ("\n\n", "utf-8")])
def test_each_line_names_the_cause_of_one_run(tmp_path: Path, end: str, encoding: str) -> None:
    """Windows의 줄 끝과 BOM, 빈 줄이 있어도 읽는다."""
    lines = [line(), line("B01", 3, "기타")]
    assert read(tmp_path, *lines, end=end, encoding=encoding) == {("A01", 1): "해제 건 처리", ("B01", 3): "기타"}


@pytest.mark.parametrize(
    ("bad", "told"),
    [
        ("{", "JSON 한 줄이어야"),
        ("[]", "JSON 한 줄이어야"),
        ('{"question_id": "A01", "repeat": 1, "cause": "기타"}', "JSON 한 줄이어야"),  # why가 없다
        (line(why=None), "JSON 한 줄이어야"),
        (line(question_id=["A01"]), "JSON 한 줄이어야"),
        (line("A02"), "A02 1회차는 이번 채점에서 'SQL 결과 틀림'이 아닙니다"),
        (line("B01", 1), "B01 1회차는 이번 채점에서"),
        (line("A01", "1"), "A01 1회차는 이번 채점에서"),  # 회차는 숫자로 적는다
        (line("A01", 2, "해제"), "cause는 이 가운데 하나여야 합니다: 지역·기간·면적 조건, "),
        (line("A01", 2, why=" "), "why가 비어 있습니다"),
        (line(), "A01 1회차를 두 번 적었습니다"),
    ],
)
def test_line_that_does_not_fit_stops_the_grading(tmp_path: Path, bad: str, told: str) -> None:
    with pytest.raises(EvaluateError, match=r"run_causes\.jsonl의 2번째 줄이 맞지 않습니다\. ") as caught:
        read(tmp_path, line(), bad)
    assert told in str(caught.value)
